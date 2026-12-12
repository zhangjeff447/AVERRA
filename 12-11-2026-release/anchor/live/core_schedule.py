"""Calculate the two core investment sessions for a calendar week."""
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

from strategy_b.planner import core_envelope

import exchange_calendars

from paper_forward import ET, cents
from sale_credit import booked_order_cap
from trade_window import quant_window_open
import l2r_sleeve as L2R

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


# 用户 2026-11-28 指定（R32）：每周两笔定投各提前到"前一个交易日收盘前 5 分钟"买入。
# 常规日 15:55；前一日是半日市时为 12:55。买入日、金额、拆分、VOO/SMH/QQQ 比例与冷却规则不变。
CORE_LEAD = timedelta(minutes=5)
OWNER_CATCHUP_DAY = '2026-12-03'
# 用户 2026-12-10："没有买到就当天后面补买"。定投时点那一分钟没买成（系统出错、数据没到、同一分钟量化卖出优先等），
# 同一天收盘前剩下的几分钟（常规日 15:56–15:59，半日市 12:56–12:59）接着补买。补买沿用时点那一分钟的批次编号，
# 已经发出的订单不会再发；时点那一分钟完全没跑到时，补买时段也可以锁定批次（12-03 那次一次性补买只能续完已锁定的批次）。


def _slot_time(cal, day):
    return cal.session_close(day).to_pydatetime().astimezone(ET) - CORE_LEAD


def core_slot(now):
    """Return the scheduled weekly session funded by a buy in this minute (slot minute or same-day catch-up), else None."""
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now = now.astimezone(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.date().isoformat()
    if not cal.is_session(day):
        return None
    slot = _slot_time(cal, day)
    if not slot <= now < slot + CORE_LEAD:
        return None
    target = cal.next_session(day).date()
    return target if target in weekly_sessions(target) else None


def core_window_open(now):
    return core_slot(now) is not None


def source_capacity(books, broker, source):
    total = max(0, cents(books['cash_cents']['CORE']) - 25)
    dividend = cents(books.get('core_dividend_cents', 0))
    if dividend > total:
        raise ValueError('unreconciled_core_dividend_balance')
    if source == 'L2R':
        return L2R.pool_capacity(books, broker)
    # 2026-12-09: the L2R pool (sale proceeds waiting to be rebought) is never spent by the weekly batch; 0 when L2R is unused.
    pool = cents(books.get('l2r_pool_cents', 0))
    return min(dividend if source == 'DIVIDEND' else max(0, total - dividend - pool), booked_order_cap(books, broker))


def batch_id(now, source):
    if source == 'WEEKLY' and core_slot(now):
        # 补买的几分钟和时点那一分钟是同一个批次（编号按时点那一分钟）。
        now = _slot_time(exchange_calendars.get_calendar('XNYS'), now.astimezone(ET).date().isoformat())
    return now.strftime('%Y-%m-%dT%H:%M') + ':' + source


def allocate(amount, weights, books, broker, now, *, state, policy, qqq_share, l2r_hold=None):
    """2026-12-09: with L2R on, 20% (rounded down to the cent) of the batch buys the sleeve symbol first."""
    if l2r_hold is None:
        return _allocate_core(amount, weights, books, broker, now, state=state, policy=policy, qqq_share=qqq_share)
    if l2r_hold not in L2R.L2R_SYMBOLS:
        raise ValueError('invalid_l2r_hold')
    sleeve = int(amount * L2R.SHARE)
    amounts = _allocate_core(amount - sleeve, weights, books, broker, now, state=state, policy=policy, qqq_share=qqq_share)
    return {**amounts, l2r_hold: sleeve} if sleeve else amounts


def _allocate_core(amount, weights, books, broker, now, *, state, policy, qqq_share):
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


def core_batches(db, books, broker, now, weights, *, state=None, policy=None, qqq_share='0', l2r_hold=None):
    """Persist the confirmed weekly amount and the amounts offered per window."""
    now = now.astimezone(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.date()
    if not cal.is_session(day.isoformat()) or not cal.session_open(day.isoformat()) <= now < cal.session_close(day.isoformat()):
        return {}
    if sum(Decimal(x) for x in weights.values()) != 1 or set(weights) != {'VOO', 'SMH'}:
        raise ValueError('invalid_core_mode_weights')
    target = core_slot(now)
    weekly = target is not None
    dividend = source_capacity(books, broker, 'DIVIDEND')
    if l2r_hold is not None and not quant_window_open(now, cal):
        # 2026-12-09 L2R: the sleeve leg can only be sent 10:00-16:00 (the writer's window), so dividends wait for it.
        dividend = 0
    if not weekly and dividend < 100:
        return {}
    db.execute('CREATE TABLE IF NOT EXISTS anchor_core_weeks (first_day TEXT PRIMARY KEY, budget INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS anchor_core_batches (id TEXT PRIMARY KEY, amounts TEXT NOT NULL)')
    batch = {}
    with db:
        db.execute('BEGIN IMMEDIATE')
        if weekly:
            first, _ = weekly_sessions(target)
            # Either scheduled session can initialize a missing weekly budget.
            # Persist once so a restart cannot allocate the cash again.
            if first == target or not db.execute(
                    "SELECT 1 FROM anchor_core_weeks WHERE first_day=?", (first.isoformat(),)).fetchone():
                db.execute('INSERT OR IGNORE INTO anchor_core_weeks VALUES (?,?)',
                           (first.isoformat(), source_capacity(books, broker, 'WEEKLY')))
            row = db.execute('SELECT budget FROM anchor_core_weeks WHERE first_day=?', (first.isoformat(),)).fetchone()
            if row:
                budget = row[0] // 2 + (row[0] % 2 if target != first else 0)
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
                               qqq_share=qqq_share, l2r_hold=l2r_hold)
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
