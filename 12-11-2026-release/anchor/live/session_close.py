"""Produce a completed-session risk checkpoint from the reconciled Anchor ledger."""
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
import json
import sqlite3

import exchange_calendars

from anchor_cycle import open_intent, reconciled_books
from manual_overlay import TABLE as MANUAL_TABLE, fold
from ledger_rollforward import owner_cash_credits
from cash_flow import allocate_cash_events
from cash_receipts import cash_history, opening_month
from monthly_sweep import record_sweep
from native_order import TERMINAL
from paper_forward import ET, shares, timestamp
from risk_checkpoint import record_close


def completed_session(ledger, risk_path, broker, opening, daily, previous, official_closes, now, *, snapshot=None):
    """Caller supplies same-session finished closing bars, separately from broker live quotes."""
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.astimezone(ET).date().isoformat()
    if not cal.is_session(day) or now < cal.session_close(day):
        raise ValueError('close_session_not_complete')
    prior = cal.previous_session(day).date().isoformat()
    if previous['valued_through'] != prior or daily['known_through'] != prior:
        raise ValueError('close_baseline_not_previous_session')
    prior_close = cal.session_close(prior).to_pydatetime()
    snap = broker.read(()) if snapshot is None else snapshot
    at = max(now,timestamp(snap['as_of']))
    cutoff = timestamp(previous['cash_cutoff']) if previous.get('cash_cutoff') else prior_close
    if not snap['complete_orders'] or snap['pending_approvals'] or any(
            order['state'] not in TERMINAL for order in snap['orders']):
        raise ValueError('close_has_unresolved_broker_orders')
    with closing(sqlite3.connect(ledger)) as db:
        if open_intent(db):
            raise ValueError('close_has_unresolved_local_intent')
        books = reconciled_books(db,opening,snap,at,daily['regimes_by_close'],
                                 isolate_unattributed_increase=True)
        positions = books['positions']['QUANT']
        values = []
        for symbol, quantity in positions.items():
            mark = official_closes.get(symbol) or {}
            if mark.get('session') != day or not shares(mark.get('close',0)):
                raise ValueError('same_day_official_close_missing:'+symbol)
            values.append(shares(mark['close'])*shares(quantity))
        events = cash_history(db,opening['account_hash'],snap.get('external_cash_events'))
        opening_at = timestamp(opening['opening_snapshot']['asof'])
        seed = opening_month(db,opening['account_hash'],opening_at.astimezone(ET).strftime('%Y-%m'))
        # 2026-12-09: fold first, so today's option gain credited to QUANT is a deposit on every run (restart-safe).
        folded = fold(db, day, at.isoformat(), books)
        if folded:
            books['unallocated_cash_cents'] -= folded['folded_increase_cents']
            books['cash_cents']['QUANT'] += folded['option_to_quant_cents']
        credits = allocate_cash_events([e for e in events if e['kind']=='DEPOSIT'],
                                       since=opening_at,now=at,regimes=daily['regimes_by_close'],
                                       quant_symbols=set(),tagged=True,opening_month=seed)
        credits += owner_cash_credits(db, opening_at, at)
        if not previous.get('cash_cutoff') and any(
                c[0] > prior_close and c[0].astimezone(ET).date().isoformat() == prior for c in credits):
            raise ValueError('previous_close_deposit_cutoff_unknown')
        deposit_cents = int(sum(c[2] for c in credits if c[0] > cutoff)*100)
        transfers = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_sweeps' AND type='table'").fetchone():
            transfers = db.execute('SELECT amount_cents,reserved_at FROM anchor_sweeps').fetchall()
        todays_sweep = sum(amt for amt,at in transfers if timestamp(at).astimezone(ET).date().isoformat()==day)
        # Option losses QUANT paid today leave the sleeve like a transfer out, so drawdown ignores them.
        option_loss = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type='table'", (MANUAL_TABLE,)).fetchone():
            option_loss = -sum(min(0, json.loads(raw).get('QUANT', 0)) for stamp, raw in db.execute(
                f'SELECT recorded_at,cash_json FROM {MANUAL_TABLE}') if cutoff < timestamp(stamp) <= at)
    new_sweep = 0
    if not todays_sweep:
        new_sweep = record_sweep(ledger,events,books,regime=daily['regime'],opening_at=opening_at,at=at,
                                 t0_used_cents=sum(row['spent_cents'] for row in books['same_day_quant_sales']))
    cents = int((sum(values)*100).quantize(Decimal(1),rounding=ROUND_HALF_UP)) if values else 0
    nav = books['cash_cents']['QUANT']+books['unsettled_sale_cash_cents']+cents-new_sweep
    return record_close(risk_path,day,valuation=dict(price_session=day,nav_cents=nav,cash_cutoff=at.isoformat(),
                        deposit_cents=deposit_cents,transfer_out_cents=todays_sweep+new_sweep+option_loss),
                        previous=previous,now=at,transition=daily.get('session_risk'))
