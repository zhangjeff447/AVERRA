"""Calculate the two core investment sessions for a calendar week."""
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

from strategy_b.planner import core_envelope

import exchange_calendars

from paper_forward import ET, cents
from sale_credit import settled_order_cap

ANCHOR_POLICY = json.loads(Path(__file__).with_name('anchor-policy-20261126.json').read_text())


def weekly_sessions(day):
    if not isinstance(day, date):
        raise ValueError('date_required')
    monday = day - timedelta(days=day.weekday())
    friday = monday + timedelta(days=4)
    cal = exchange_calendars.get_calendar('XNYS')
    first = cal.date_to_session(monday.isoformat(), direction='next').date()
    second = cal.date_to_session(friday.isoformat(), direction='previous').date()
    if first > monday + timedelta(days=1) or second < monday + timedelta(days=3) or first >= second:
        raise ValueError('weekly_schedule_unavailable')
    return first, second


def core_window_open(now):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now = now.astimezone(ET)
    return (now.hour, now.minute) == (11, 0) and now.date() in weekly_sessions(now.date())


def source_capacity(books, broker, source):
    total = max(0, cents(books['cash_cents']['CORE']) - 25)
    dividend = cents(books.get('core_dividend_cents', 0))
    if dividend > total:
        raise ValueError('unreconciled_core_dividend_balance')
    return min(dividend if source == 'DIVIDEND' else total - dividend, settled_order_cap(books, broker))


def batch_id(now, source):
    return now.strftime('%Y-%m-%dT%H:%M') + ':' + source


def allocate(amount, weights, books, broker, now, *, state, policy, qqq_share):
    share = Decimal(qqq_share)
    if not share.is_finite() or not 0 <= share <= 1:
        raise ValueError('invalid_qqq_core_share')
    qqq = int(amount * share)
    remainder = amount - qqq
    if not share:
        voo = int(amount * Decimal(weights['VOO']))
        return {'VOO': voo, 'SMH': amount - voo}
    from anchor_broker import verify_quote
    symbols = ('VOO', 'SMH')
    quantities = {s: Decimal(books['positions']['CORE'].get(s, '0')) for s in symbols}
    prices = {s: Decimal(0) for s in symbols}
    for symbol, quantity in quantities.items():
        if quantity:
            quote = broker['quotes'][symbol]
            verify_quote(quote, now)
            prices[symbol] = Decimal(quote['last'])
    cash = Decimal(remainder) / 100
    snap = SimpleNamespace(core_cash=cash, available=cash + Decimal(policy['execution']['cash_buffer']),
                           quantities=quantities, prices=prices)
    floors = dict(policy['core_floor'])
    if state == 'DEFENSIVE':
        floors['SMH'] = '0'
    amounts = core_envelope(snap, weights, floors, policy)
    return {'QQQ': qqq, **{s: int(v * 100) for s, v in amounts.items()}}


def core_batches(db, books, broker, now, weights, *, state=None, policy=None, qqq_share='0'):
    """Persist the confirmed weekly amount and the amounts offered per window."""
    now = now.astimezone(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.date()
    if not cal.is_session(day.isoformat()) or not cal.session_open(day.isoformat()) <= now < cal.session_close(day.isoformat()):
        return {}
    if sum(Decimal(x) for x in weights.values()) != 1 or set(weights) != {'VOO', 'SMH'}:
        raise ValueError('invalid_core_mode_weights')
    weekly = core_window_open(now)
    dividend = source_capacity(books, broker, 'DIVIDEND')
    if not weekly and dividend < 100:
        return {}
    db.execute('CREATE TABLE IF NOT EXISTS anchor_core_weeks (first_day TEXT PRIMARY KEY, budget INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS anchor_core_batches (id TEXT PRIMARY KEY, amounts TEXT NOT NULL)')
    batch = {}
    with db:
        db.execute('BEGIN IMMEDIATE')
        if weekly:
            first, _ = weekly_sessions(day)
            # Either scheduled session can initialize a missing weekly budget.
            # Persist once so a restart cannot allocate the cash again.
            if first == day or not db.execute(
                    "SELECT 1 FROM anchor_core_weeks WHERE first_day=?", (first.isoformat(),)).fetchone():
                db.execute('INSERT OR IGNORE INTO anchor_core_weeks VALUES (?,?)',
                           (first.isoformat(), source_capacity(books, broker, 'WEEKLY')))
            row = db.execute('SELECT budget FROM anchor_core_weeks WHERE first_day=?', (first.isoformat(),)).fetchone()
            if row:
                budget = row[0] // 2 + (row[0] % 2 if day != first else 0)
                batch['WEEKLY'] = min(budget, source_capacity(books, broker, 'WEEKLY'))
        if dividend >= 100:
            batch['DIVIDEND'] = dividend
        for source, amount in batch.items():
            key = batch_id(now, source)
            stored = db.execute('SELECT amounts FROM anchor_core_batches WHERE id=?', (key,)).fetchone()
            if stored:
                batch[source] = json.loads(stored[0])
                continue
            amounts = allocate(amount, weights, books, broker, now, state=state, policy=policy,
                               qqq_share=qqq_share)
            db.execute('INSERT OR IGNORE INTO anchor_core_batches VALUES (?,?)', (key, json.dumps(amounts)))
            batch[source] = json.loads(db.execute('SELECT amounts FROM anchor_core_batches WHERE id=?', (key,)).fetchone()[0])
    return batch


def verify_core_order(db, order, books, broker, now):
    source = order.get('core_source')
    if source not in ('WEEKLY', 'DIVIDEND') or source == 'WEEKLY' and not core_window_open(now):
        raise ValueError('wrong_core_window_or_funding_source')
    key = batch_id(now, source)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_core_batches' AND type='table'").fetchone():
        raise ValueError('core_batch_journal_required')
    row = db.execute('SELECT amounts FROM anchor_core_batches WHERE id=?', (key,)).fetchone()
    symbol, amount = order['symbol'], cents(order['budget_cents'])
    if (order['id'] != f'{key}:{symbol}' or not row or amount != json.loads(row[0]).get(symbol)
            or amount > source_capacity(books, broker, source)):
        raise ValueError('core_order_exceeds_reconciled_batch')
