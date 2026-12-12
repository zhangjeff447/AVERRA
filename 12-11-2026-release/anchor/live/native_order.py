"""Anchor's native order boundary. The deployment layer supplies the write transport."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
import sqlite3
from uuid import NAMESPACE_URL, uuid5

import exchange_calendars

from etf.execution import preview_reason
from tools.approval_compatibility import approval_required, order_from_response, response_from_error

from anchor_broker import verify_quote
from core_schedule import verify_core_order
from sale_credit import booked_order_cap, broker_order_cap, sale_credit_proof
from trade_window import OutsideQuantWindow, quant_window_open
from paper_forward import (CORE, CORE_SELL_PERMITS, ET, FROZEN_SHA, L2R_SYMBOLS, TRACKS, authorize_equity_side, cents,
                           fresh, identity, shares, timestamp)
from l2r_sleeve import SELF_VERIFIED as L2R_SELF_VERIFIED, verify_l2r_order

# 2026-11-30: a failure before anything reaches the broker (state REJECTED_BEFORE_SUBMIT, no broker id)
# may be retried later the same day under a new reference: at most MAX_ATTEMPTS per order id, spaced
# RETRY_AFTER apart. Anything that may have reached the broker is never retried.
MAX_ATTEMPTS = 3
RETRY_AFTER_SECONDS = 15 * 60
IDENTITY_KEYS = ('id', 'symbol', 'side', 'book')
ATTEMPTS_SQL = """CREATE TABLE IF NOT EXISTS native_attempts (
    ref TEXT PRIMARY KEY, order_id TEXT NOT NULL, failed_at TEXT NOT NULL, error_type TEXT NOT NULL, reason TEXT NOT NULL)"""


def clean_rejection(state, broker_id):
    return state == 'REJECTED_BEFORE_SUBMIT' and broker_id is None


SAFE_REASON = re.compile(r'[a-z]+(?:_[a-z0-9]+)+(?::[A-Za-z0-9._\-]{1,40}){0,2}')
TERMINAL = ('filled', 'canceled', 'cancelled', 'rejected', 'failed', 'expired', 'voided', 'partially_filled_rest_cancelled')


def order_payload(order, account):
    symbol, side = order['symbol'], order['side']
    authorize_equity_side(symbol, side, core_sell_ok=order.get('l2r') == 'up')
    if symbol != symbol.strip().upper():
        raise ValueError('invalid_order_symbol')
    params = dict(account_number=identity(account), symbol=symbol, side=side.lower(),
                  type='market', market_hours='regular_hours', time_in_force='gfd')
    row = dict(symbol=symbol, side=side)
    if side == 'BUY':
        amount = cents(order['budget_cents'])
        if amount < 100 or 'quantity' in order:
            raise ValueError('notional_buy_required')
        row['amount'] = params['dollar_amount'] = str(Decimal(amount) / 100)
    else:
        qty = shares(order['quantity'])
        if not qty or 'budget_cents' in order:
            raise ValueError('share_sell_required')
        row['quantity'] = params['quantity'] = str(qty)
    return params, row


def check_order(decision, snapshot, account_hash, now, *, db=None):
    """Compare the strategy's sleeve capacities to actual fresh broker capacity."""
    order, books = decision['order'], decision['books']
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now = now.astimezone(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.date().isoformat()
    if not cal.is_session(day) or not cal.session_open(day) <= now < cal.session_close(day):
        raise ValueError('outside_regular_session')
    if (decision.get('strategy_sha256') != FROZEN_SHA or decision.get('funding_mode') != TRACKS[0]
            or decision.get('signal_through') != cal.previous_session(day).date().isoformat()):
        raise ValueError('frozen_live_strategy_decision_required')
    fresh(timestamp(snapshot['as_of']), now)
    if snapshot['account_hash'] != account_hash or snapshot['complete_orders'] is not True:
        raise ValueError('unverified_broker_snapshot')
    if snapshot['pending_approvals'] or any(o.get('state') not in TERMINAL for o in snapshot['orders']):
        raise ValueError('unresolved_broker_order_or_approval')
    symbol, side, sleeve = (order[k] for k in ('symbol', 'side', 'book'))
    tag = order.get('l2r')
    authorize_equity_side(symbol, side, core_sell_ok=tag == 'up')
    expected = 'CORE' if symbol in CORE or (tag and symbol in L2R_SYMBOLS) else 'QUANT'
    if sleeve != expected:
        raise ValueError('wrong_sleeve_or_core_window')
    if sleeve == 'CORE':
        if db is None:
            raise ValueError('core_batch_journal_required')
        if tag in L2R_SELF_VERIFIED:
            verify_l2r_order(db, order, books, snapshot, now)
        else:
            verify_core_order(db, order, books, snapshot, now)
    if sleeve == 'QUANT' and not quant_window_open(now, cal):
        raise OutsideQuantWindow()
    if sleeve == 'QUANT' and side == 'BUY' and (
        decision.get('volatility_allows_quant_buy') is not True or symbol not in decision.get('eligible_buys', ())
    ):
        raise ValueError('no_verified_quant_buy_signal')
    if books['account_hash'] != account_hash:
        raise ValueError('wrong_sleeve_account')
    fresh(timestamp(books['as_of']), now)
    balances = books['cash_cents']
    if set(balances) != {'CORE', 'QUANT'}:
        raise ValueError('invalid_sleeve_balances')
    broker_safe = broker_order_cap(snapshot)
    outside_cash = books.get('outside_cash_cents', 0)
    if type(outside_cash) is not int or outside_cash > 0:
        raise ValueError('invalid_sleeve_balances')
    # OUTSIDE is only ever a non-positive balance left by the user's own trades.
    total = sum(cents(balances[name]) for name in ('CORE', 'QUANT')) + outside_cash
    # The books include the original separately held $0.25 account buffer.
    if total > broker_safe + 25:
        raise ValueError('sleeve_cash_unreconciled')
    holdings = books['positions']
    if set(holdings) != {'CORE', 'QUANT'}:
        raise ValueError('unverified_sleeve_positions')
    # 2026-12-09: an L2R symbol held by CORE is never QUANT; the user's own shares of it stay OUTSIDE (L2R then pauses).
    core_like = CORE | {s for s in L2R_SYMBOLS if shares(holdings['CORE'].get(s, '0'))}
    combined = {}
    for name, positions in holdings.items():
        for held_symbol, raw_qty in positions.items():
            qty = shares(raw_qty)
            if not qty:
                continue
            if (held_symbol in core_like) != (name == 'CORE'):
                raise ValueError('wrong_sleeve_positions')
            combined[held_symbol] = qty
    owned = dict(combined)
    for held_symbol, raw_qty in (books.get('outside_positions') or {}).items():
        qty = shares(raw_qty)
        if qty < 0 or held_symbol in CORE:
            raise ValueError('wrong_sleeve_positions')
        if qty:
            owned[held_symbol] = owned.get(held_symbol, Decimal(0)) + qty
    known = {s: shares(row['quantity']) for s, row in snapshot['positions'].items()}
    if owned != known:
        raise ValueError('sleeve_positions_unreconciled')
    verify_quote(snapshot['quotes'][symbol], now)
    if side == 'BUY':
        available = min(cents(balances[sleeve]), booked_order_cap(books, snapshot))
        amount = cents(order['budget_cents'])
        if amount > available:
            proof = sale_credit_proof(books, snapshot, decision.get('market_regime'), day) if sleeve == 'QUANT' else None
            if not proof or order.get('t0_authorization') != proof or amount - available > int(shares(proof['broker_credit'])*100):
                raise ValueError('insufficient_settled_sleeve_cash')
    else:
        if not (tag and sleeve == 'CORE') and shares(order.get('basis_per_share', '0')) <= 0:
            raise ValueError('sell_basis_unverified')
        qty = shares(order['quantity'])
        available = snapshot['positions'].get(symbol, {}).get('sellable', '0')
        if qty > min(shares(available), shares(holdings[sleeve].get(symbol, '0'))):
            raise ValueError('not_enough_sellable_shares')
    return day


def execute(path, broker, write_call, decision, refresh_decision, *, now=lambda: datetime.now(timezone.utc)):
    """Reserve, review, independently reread/replan, and submit exactly once.

    This function must be invoked by the single appointed execution process.
    The native read adapter is separate from the explicitly injected write transport.
    """
    order, books = decision['order'], decision['books']
    CORE_SELL_PERMITS.clear()   # 2026-12-09: a core-sale permit never outlives the order it was made for
    before = broker.read([order['symbol']])
    with closing(sqlite3.connect(path)) as db:
        day = check_order(decision, before, broker.expected_account_hash, now(), db=db)
    if sha256(str(broker.account).encode()).hexdigest() != broker.expected_account_hash:
        raise ValueError('write_account_binding_changed')
    account = broker.account
    params, row = order_payload(order, account)
    base_ref = str(uuid5(NAMESPACE_URL, ':'.join((broker.expected_account_hash, day, identity(order['id'])))))
    ref = base_ref
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS native_intents (
                ref TEXT PRIMARY KEY, state TEXT NOT NULL, order_json TEXT NOT NULL, broker_id TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS native_one_open ON native_intents((1))
                WHERE state NOT IN ('REJECTED_BEFORE_SUBMIT','FILLED','CANCELED','REJECTED');
        ''')
        fills = set()
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute(ATTEMPTS_SQL)
            existing = db.execute('SELECT state, order_json, broker_id FROM native_intents WHERE ref = ?', (ref,)).fetchone()
            if existing:
                prior = db.execute("SELECT state, broker_id FROM native_intents WHERE json_extract(order_json,'$.id') = ?",
                                   (order['id'],)).fetchall()
                stored = json.loads(existing[1])
                # 2026-12-01: a retry is re-planned at new prices, so its budget may differ from the first
                # attempt's. Only the identity must match, and only while nothing earlier reached the broker.
                if stored != order and not (all(clean_rejection(*row) for row in prior)
                                            and all(stored.get(k) == order.get(k) for k in IDENTITY_KEYS)):
                    raise ValueError('intent_order_changed')
                if not all(clean_rejection(*row) for row in prior):
                    return existing[0] if not clean_rejection(existing[0], existing[2]) else next(
                        row[0] for row in prior if not clean_rejection(*row))
                if len(prior) >= MAX_ATTEMPTS:
                    return 'REJECTED_BEFORE_SUBMIT'
                # Retry under a new reference: nothing with the earlier references ever reached the broker.
                ref = str(uuid5(NAMESPACE_URL, ':'.join((broker.expected_account_hash, day,
                                                         identity(order['id']) + f'#retry{len(prior)}'))))
                if db.execute('SELECT 1 FROM native_intents WHERE ref = ?', (ref,)).fetchone():
                    raise ValueError('retry_reference_collision')
            if db.execute("SELECT 1 FROM native_intents WHERE state NOT IN ('REJECTED_BEFORE_SUBMIT','FILLED','CANCELED','REJECTED')").fetchone():
                return 'WAIT_UNRESOLVED_INTENT'
            ledgers = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'etf_meta' in ledgers and db.execute("SELECT 1 FROM etf_meta WHERE key='halt_reason'").fetchone():
                return 'WAIT_RECONCILIATION_HALTED'
            if 'etf_fills' in ledgers:
                fills = {row[0] for row in db.execute('SELECT id FROM etf_fills')}
                if not fills.issubset(books.get('applied_fill_ids', ())):
                    return 'WAIT_FILLED_CASH_NOT_RECONCILED'
            db.execute("INSERT INTO native_intents VALUES (?, 'RESERVED', ?, NULL)",
                       (ref, json.dumps(order, sort_keys=True)))
        permit = (order['symbol'], params.get('quantity')) if order.get('l2r') == 'up' else None
        if permit:
            CORE_SELL_PERMITS.add(permit)
        try:
            response = write_call('review_equity_order', dict(params))
            reason = preview_reason(response, row, {
                'margin_evidence': 'verified_agentic_limited_margin_no_borrowing_capability',
            })
            if reason:
                raise ValueError(reason)
            after = broker.read([order['symbol']])
            revised = refresh_decision(after)
            if revised['order'] != order or broker.account != account:
                raise ValueError('pre_submit_order_changed')
            if not fills.issubset(revised['books'].get('applied_fill_ids', ())):
                raise ValueError('pre_submit_fill_application_changed')
            if check_order(revised, after, broker.expected_account_hash, now(), db=db) != day:
                raise ValueError('pre_submit_session_changed')
        except Exception as exc:
            CORE_SELL_PERMITS.discard(permit)
            with db:
                db.execute("UPDATE native_intents SET state = 'REJECTED_BEFORE_SUBMIT' WHERE ref = ?", (ref,))
                db.execute('INSERT OR REPLACE INTO native_attempts VALUES (?,?,?,?,?)',
                           (ref, order['id'], datetime.now(timezone.utc).isoformat(), type(exc).__name__,
                            str(exc) if SAFE_REASON.fullmatch(str(exc)) else type(exc).__name__))
            raise
        with db:
            db.execute("UPDATE native_intents SET state = 'SUBMITTING' WHERE ref = ?", (ref,))
        state, broker_id = 'EXECUTION_UNKNOWN', None
        try:
            response = write_call('place_equity_order', dict(params, ref_id=ref))
            received = order_from_response(response) or {}
            broker_id = received.get('id') or received.get('order_id')
            if approval_required(response):
                state = 'AWAITING_USER_APPROVAL'
            elif broker_id:
                state = 'SUBMITTED'
        except OutsideQuantWindow:
            state = 'REJECTED_BEFORE_SUBMIT'
        except Exception as exc:
            if approval_required(response_from_error(exc)):
                state = 'AWAITING_USER_APPROVAL'
        finally:
            CORE_SELL_PERMITS.discard(permit)
        with db:
            db.execute('UPDATE native_intents SET state = ?, broker_id = ? WHERE ref = ?', (state, broker_id, ref))
        return state
