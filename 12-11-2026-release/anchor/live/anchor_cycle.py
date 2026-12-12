"""Run one first-candidate cycle against authenticated, complete broker reads."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import fcntl
import re
from pathlib import Path
import sqlite3
from time import sleep

import exchange_calendars

from cash_receipts import cash_history
from fill_sandbox import reconcile_native_order
from ledger_rollforward import rollforward
from manual_overlay import overlay, split_outside_dividends
from paper_forward import timestamp
from native_notifications import deliver_pending_fills
from native_order import MAX_ATTEMPTS, RETRY_AFTER_SECONDS, clean_rejection, execute
from paper_forward import ET
from quant_plan import core_plan, quant_plan
import l2r_sleeve as L2R
from paper_forward import L2R_SYMBOLS

TERMINAL = ('FILLED', 'CANCELED', 'REJECTED', 'REJECTED_BEFORE_SUBMIT')


SAFE_CODE = re.compile(r'[a-z]+(?:_[a-z0-9]+)+(?::[A-Za-z0-9._\-]{1,40}){0,2}')


def failure_details(exc):
    """Keep actionable internal reason codes without logging broker payloads."""
    code = str(exc)
    allowed = {
        'account_has_unsupported_assets', 'margin_in_use', 'pending_external_credit_wait',
        'cash_flow_requires_reconciliation', 'sleeve_positions_unreconciled',
        'verified_session_baseline_missing', 'quote_not_realtime', 'quote_spread_invalid',
        'close_has_unresolved_broker_orders', 'close_has_unresolved_local_intent',
        'unverified_prior_session_signals', 'native_schema_unverified',
        'no_borrowing_capability_unverified', 'close_baseline_not_previous_session',
        'manual_adjustment_invalid', 'manual_fill_unexplained', 'account_has_short_options',
    }
    # 2026-11-28：除白名单外，也保留本程序自己的错误代码（小写下划线，可带 :代码/原因），
    # 以便定位"等待数据"的原因；券商回包、带空格或其他格式的文本仍只记类型名。
    safe = SAFE_CODE.fullmatch(code) is not None
    details = {'error_type': type(exc).__name__, 'reason': code if code in allowed or safe else type(exc).__name__}
    where = failure_location(exc)
    if where:
        details['at'] = where
    return details


def failure_location(exc):
    """Innermost frame inside Anchor or the agent runtime, as file:line (no messages, no values)."""
    import traceback
    frames = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ else []
    ours = [f for f in frames if '/site-packages/' not in f.filename and '/lib/python' not in f.filename]
    if not ours:
        return None
    f = ours[-1]
    return f'{Path(f.filename).name}:{f.lineno}:{f.name}'


def open_intent(db):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='native_intents' AND type='table'").fetchone()
    if not exists:
        return None
    return db.execute('SELECT ref,state FROM native_intents WHERE state NOT IN (?,?,?,?)', TERMINAL).fetchone()


def order_availability(db, at):
    """Order ids that may not be sent now: (used for the day, waiting for a retry slot).

    An id whose every intent failed before reaching the broker (REJECTED_BEFORE_SUBMIT, no broker id)
    may be tried again RETRY_AFTER_SECONDS after its last failure, up to MAX_ATTEMPTS in total.
    """
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_intents' AND type='table'").fetchone():
        return set(), set()
    rows = {}
    for oid, ref, state, broker_id in db.execute(
            "SELECT json_extract(order_json,'$.id'), ref, state, broker_id FROM native_intents"):
        rows.setdefault(oid, []).append((ref, state, broker_id))
    failed = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='native_attempts' AND type='table'").fetchone():
        for ref, failed_at in db.execute('SELECT ref, failed_at FROM native_attempts'):
            failed[ref] = timestamp(failed_at)
    used, waiting = set(), set()
    for oid, intents in rows.items():
        if not all(clean_rejection(state, broker_id) for _, state, broker_id in intents) or len(intents) >= MAX_ATTEMPTS:
            used.add(oid)
            continue
        last = max((failed[ref] for ref, _, _ in intents if ref in failed), default=None)
        if last is not None and (at - last).total_seconds() < RETRY_AFTER_SECONDS:
            waiting.add(oid)
    return used, waiting


DRIFT_MIN_CENTS = 50
DRIFT_SHARE = 2  # percent


def within_price_drift(original, decision):
    """Keep the reviewed order when the fresh replan differs only by a small BUY budget drift.

    Entry budgets are shares x ask, scaled to the sleeve's cash, so they move by cents between two reads
    seconds apart. The reviewed amount is kept (the broker reviewed exactly that), and check_order still
    tests it against the fresh cash. Anything else that differs is returned unchanged and rejected.
    """
    revised = decision['order']
    same = {k: v for k, v in original.items() if k != 'budget_cents'} == {k: v for k, v in revised.items() if k != 'budget_cents'}
    if (not same or original.get('side') != 'BUY' or 't0_authorization' in original
            or type(original.get('budget_cents')) is not int or type(revised.get('budget_cents')) is not int):
        return decision
    limit = max(DRIFT_MIN_CENTS, original['budget_cents'] * DRIFT_SHARE // 100)
    if abs(revised['budget_cents'] - original['budget_cents']) > limit:
        return decision
    return dict(decision, order=original)


def reconciled_books(db, opening, snapshot, at, regimes=None, *, isolate_unattributed_increase=False):
    events = cash_history(db, opening['account_hash'], snapshot.get('external_cash_events'))
    events, outside_dividends = split_outside_dividends(db, events, timestamp(opening['opening_snapshot']['asof']), at)
    books = rollforward(db, opening, at, cash_events=events, regimes=regimes)
    if books['account_hash'] != snapshot['account_hash']:
        raise ValueError('sleeve_positions_unreconciled')
    # Unaudited deposits, withdrawals, fees, or trades still block. The user's own trades
    # (agent_initiated False) are attributed to CORE or OUTSIDE; since 2026-12-09 their options are QUANT's.
    # Broker cash on this connection includes unsettled sale proceeds.
    books, difference = overlay(books, snapshot, at, db, opening, outside_dividend_cents=outside_dividends)
    if difference > 1 and not isolate_unattributed_increase:
        raise ValueError('cash_flow_requires_reconciliation')
    books['unallocated_cash_cents'] = difference if difference > 1 else 0
    return books


def month_ma200_exits(db, at):
    """本月已提交（非提交前拒绝/券商拒绝）的 200 日线卖出；当月不再买回这些股票。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_intents' AND type='table'").fetchone():
        return frozenset()
    month = at.astimezone(ET).strftime('%Y-%m')
    banned = set()
    for (oid,) in db.execute("SELECT json_extract(order_json,'$.id') FROM native_intents "
                             "WHERE state NOT IN ('REJECTED_BEFORE_SUBMIT','REJECTED')"):
        parts = str(oid).split(':')
        if len(parts) == 3 and parts[2] == 'ma200-exit' and parts[0][:7] == month:
            banned.add(parts[1])
    return frozenset(banned)


def cycle(path, broker, opening, frame, policy, *, writer=None, isolate_unattributed_increase=False,
          now=lambda: datetime.now(timezone.utc)):
    lock_file = Path(path).with_suffix('.executor.lock')
    with lock_file.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'status': 'WAIT_EXECUTOR_BUSY'}
        return _cycle(path, broker, opening, frame, policy, writer=writer,
                      isolate_unattributed_increase=isolate_unattributed_increase, now=now)


def _cycle(path, broker, opening, frame, policy, *, writer, isolate_unattributed_increase, now):
    symbols = set(frame.get('targets', ())) | {s for b in opening['opening_snapshot']['books'].values() for s in b['positions']}
    if L2R.ENABLED:
        symbols |= L2R_SYMBOLS
    snapshot = broker.read(symbols)
    with closing(sqlite3.connect(path)) as db:
        pending = open_intent(db)
        if pending:
            if pending[1] == 'RESERVED':
                # A previous process died before the durable SUBMITTING transition.
                # Keep the abandoned intent and let the next eligible action proceed.
                if writer is not None and snapshot['complete_orders'] and not any(
                    row.get('ref_id') == pending[0] for row in snapshot['orders']
                ):
                    with db:
                        db.execute("UPDATE native_intents SET state='REJECTED_BEFORE_SUBMIT' WHERE ref=? AND state='RESERVED'",
                                   (pending[0],))
                    return {'status': 'RECOVERED_PRE_SUBMIT_RESERVATION'}
                return {'status': 'WAIT_UNRESOLVED_RESERVATION'}
            result = reconcile_native_order(path, pending[0], snapshot['orders'], complete=snapshot['complete_orders'])
            return {'status': result, 'reconciled_existing_order': True}

        def make_plan(current):
            at = now()
            books = reconciled_books(db, opening, current, at, frame.get('regimes_by_close'),
                                     isolate_unattributed_increase=isolate_unattributed_increase)
            quant = quant_plan(frame, books, current, at, month_ma200_exits(db, at))
            core = core_plan(frame, books, current, at, policy, db)
            if quant['reason'] == 'EXITS':
                chosen = quant
            else:
                chosen = core if core['decisions'] else quant
            if core['reason'] == 'WAIT_CORE_R41_INPUTS':
                chosen['core_status'] = core['reason']
            elif core.get('l2r_status'):
                chosen['core_status'] = core['l2r_status']
            if writer is not None and quant['reason'] == 'ENTRIES':
                chosen['quant_entry_observation'] = {
                    'at': at.isoformat(),
                    'symbols': [d['order']['symbol'] for d in quant['decisions']],
                }
            if 'quant_observation' in quant:
                chosen['quant_observation'] = quant['quant_observation']
            if books['unallocated_cash_cents']:
                chosen['unallocated_cash_cents'] = books['unallocated_cash_cents']
            if books.get('manual_overlay'):
                chosen['manual_overlay'] = books['manual_overlay']
            return chosen

        plan = make_plan(snapshot)
        unallocated = {k: plan[k] for k in ('unallocated_cash_cents', 'manual_overlay', 'core_status') if k in plan}
        if 'quant_entry_observation' in plan:
            unallocated['quant_entry_observation'] = plan['quant_entry_observation']
        if 'quant_observation' in plan:
            unallocated['quant_observation'] = plan['quant_observation']
        if not plan['decisions']:
            return {'status': plan['reason'], 'orders': 0, **unallocated}
        if writer is None:
            return {'status': 'READ_ONLY_ORDER_CANDIDATES', 'orders': len(plan['decisions']), **unallocated}
        used, waiting = order_availability(db, now())
        first = next((d for d in plan['decisions'] if d['order']['id'] not in used | waiting), None)
        if first is None:
            if any(d['order']['id'] in waiting for d in plan['decisions']):
                return {'status': 'WAIT_ORDER_RETRY', 'orders': 0, **unallocated}
            return {'status': 'PLAN_ORDERS_ALREADY_USED', 'orders': 0}

        def replan(current):
            # 2026-12-01: the native boundary rereads only the order's own symbol, but entries are sized
            # from every target's quote; replan from a full fresh read of the same symbols as the first plan.
            full = broker.read(symbols)
            match = next((d for d in make_plan(full)['decisions'] if d['order']['id'] == first['order']['id']), None)
            if match is None:
                return {'order': None}
            return within_price_drift(first['order'], match)

        result = {'status': execute(path, broker, writer, first, replan, now=now), **unallocated}
        if first['order']['book'] == 'CORE':
            result['core_order_pending'] = True
        return result


def run_session(path, broker, opening, frame_at, policy, record, *, writer=None,
                send_fill=None, isolate_cash=False, now=lambda: datetime.now(timezone.utc), wait=sleep):
    """Run one exchange session on ET minute boundaries, using fresh inputs each time."""
    current = now().astimezone(ET)
    day = current.date().isoformat()
    calendar = exchange_calendars.get_calendar('XNYS')
    if not calendar.is_session(day):
        return
    if send_fill is not None and writer is None:
        raise ValueError('fill_sender_requires_appointed_executor')
    opened = calendar.session_open(day).to_pydatetime().astimezone(ET)
    closed = calendar.session_close(day).to_pydatetime().astimezone(ET)
    minute = timedelta(minutes=1)
    tick = max(opened, current.replace(second=0, microsecond=0))
    while tick < closed:
        current = now().astimezone(ET)
        if current < tick:
            wait((tick-current).total_seconds())
            continue
        if current >= min(tick+minute, closed):
            tick = current.replace(second=0, microsecond=0)
            continue
        try:
            frame = frame_at(current)
            if frame is None:
                result = {'status':'WAIT_MARKET_INPUTS'}
            else:
                result = cycle(path,broker,opening,frame,policy,writer=writer,now=now,
                               isolate_unattributed_increase=isolate_cash)
                # 2026-12-09 L2R: a weekly batch has a 4th (sleeve) leg; 6 reruns let all 4 go out within the slot minute.
                for _ in range(6 if L2R.ENABLED else 4):
                    if not result.get('core_order_pending') and not result.get('reconciled_existing_order'):
                        break
                    if now() + timedelta(seconds=2) >= min(tick+minute, closed):
                        break
                    record(tick,result)
                    wait(2)
                    if now() >= min(tick+minute, closed):
                        break
                    result = cycle(path,broker,opening,frame,policy,writer=writer,now=now,
                                   isolate_unattributed_increase=isolate_cash)
        except Exception as exc:
            # 2026-11-30: any failure (not only OS/Value/Runtime errors) is recorded for this minute and the
            # session continues; previously other types escaped, re-entered the session and left no record.
            result = {'status':'WAIT_CYCLE_DATA', **failure_details(exc)}
        record(tick,result)
        if send_fill is not None:
            deliver_pending_fills(path, send_fill)
        tick += minute
