"""Reconcile and seal a single shared opening ledger for the two paper tracks."""
from contextlib import closing
import json
import sqlite3

from etf.funds import normalize

from paper_forward import CORE, ET, balances, canonical, fresh, identity, shares, timestamp, validate_deposit

EXCEPTION_CENTS = 8638
EXCEPTION_DAY = '2026-11-23'


def to_cents(value):
    scaled = shares(value) * 100
    if scaled != scaled.to_integral_value():
        raise ValueError('non_cent_cash_amount')
    return int(scaled)


def match_transfer(raw, now):
    funds = raw['funds']
    events = funds.get('external_cash_events')
    if not isinstance(events, list):
        raise ValueError('broker_transfer_history_unavailable')
    verified = {}
    for event in events:
        transfer_id = identity(event.get('id'))
        if transfer_id in verified and verified[transfer_id] != event:
            raise ValueError('conflicting_broker_transfer')
        verified[transfer_id] = event
    matches = []
    for row in verified.values():
        if row.get('kind') != 'DEPOSIT' or row.get('status') != 'completed' or row.get('source') != 'broker':
            continue
        if row.get('currency', 'USD') != 'USD' or to_cents(row['net_amount']) != EXCEPTION_CENTS:
            continue
        settled = timestamp(row['received_at'])
        if settled <= now and settled.astimezone(ET).date() == now.astimezone(ET).date():
            matches.append((row['id'], settled))
    if len(matches) != 1:
        raise ValueError('matching_broker_transfer_not_unique')
    transfer_id, settled = matches[0]
    return dict(broker_transfer_id=transfer_id, status='SETTLED', allocation='QUANT',
                amount_cents=EXCEPTION_CENTS, settled_at=settled.isoformat())


def match_receipt(receipt, account_hash, now):
    if (now.date().isoformat() != EXCEPTION_DAY or receipt.get('initiated_day') != EXCEPTION_DAY
            or receipt.get('account_hash') != account_hash or receipt.get('source') != 'Robinhood app'
            or receipt.get('status') != 'Completed' or receipt.get('amount_cents') != EXCEPTION_CENTS
            or receipt.get('from') != 'Individual' or receipt.get('to') != 'MCP'
            or receipt.get('approved_allocation') != 'QUANT_ONLY_ONCE'):
        raise ValueError('receipt_does_not_match_one_time_allocation')
    observed = timestamp(receipt['observed_at'])
    if observed > now or observed.astimezone(ET).date().isoformat() != EXCEPTION_DAY:
        raise ValueError('completed_receipt_time_unverified')
    sha = receipt.get('image_sha256', '')
    if len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
        raise ValueError('receipt_attachment_unverified')
    key = canonical([account_hash, EXCEPTION_DAY, EXCEPTION_CENTS, 'QUANT_ONLY_ONCE'])
    return dict(local_transfer_key='owner-receipt:' + key, source='owner_supplied_robinhood_receipt',
                status='SETTLED', allocation='QUANT', amount_cents=EXCEPTION_CENTS,
                verified_completed_at=observed.isoformat(), image_sha256=sha)


def prepare_opening(raw, account_hash, now, *, manual_receipt=None):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now = now.astimezone(ET)
    if raw.get('account_hash') != account_hash:
        raise ValueError('unexpected_account')
    if manual_receipt is not None and raw['funds'].get('external_cash_events') is None:
        event = match_receipt(manual_receipt, account_hash, now)
        id_field = 'local_transfer_key'
    else:
        event = match_transfer(raw, now)
        id_field = 'broker_transfer_id'
    if raw.get('pending_approvals') != []:
        raise ValueError('unresolved_opening_approval')
    fresh(timestamp(raw['as_of']), now)
    normalized = normalize(raw, now=now)
    funds = normalized['funds']
    if shares(funds.get('unsettled_funds')) or shares(normalized['pending_external_credits']):
        raise ValueError('opening_has_unsettled_cash')
    total = to_cents(normalized['cash_for_weight'])
    spendable = to_cents(normalized['safe_cash'])
    if spendable < EXCEPTION_CENTS:
        raise ValueError('settled_cash_cannot_cover_exception')
    positions = {symbol: amount for symbol, amount in normalized['quantities'].items() if shares(amount)}
    if set(positions) - CORE:
        raise ValueError('opening_has_unattributed_positions')
    # This is a one-time migration from the core-only book. The approved deposit
    # moves from already-reported cash to the quant sleeve without increasing cash.
    snapshot = dict(asof=raw['as_of'], settled_own_cash_cents=total,
                    broker_positions=positions, unresolved_intents=[], pending_approvals=[],
                    books={'CORE': {'cash_cents': total - EXCEPTION_CENTS, 'positions': positions},
                           'QUANT': {'cash_cents': EXCEPTION_CENTS, 'positions': {}}},
                    matched_deposits=[{id_field: event[id_field], 'book': 'QUANT',
                                       'amount_cents': EXCEPTION_CENTS}],
                    unleveraged_buying_power_cents=spendable, margin_used_cents=0,
                    sellable_shares=normalized['sellable'], first_regular_monthly_installment=False,
                    applied_internal_transfer_ids=[])
    balances(snapshot)
    validate_deposit(event, snapshot, now)
    return dict(account_hash=account_hash, deposit=event, opening_snapshot=snapshot)


def seal_opening(path, raw, account_hash, now, *, manual_receipt=None):
    """Seal one reconciled baseline. Identical replay is safe across restarts."""
    evidence = prepare_opening(raw, account_hash, now, manual_receipt=manual_receipt)
    event = evidence['deposit']
    transfer_key = event.get('broker_transfer_id') or event['local_transfer_key']
    digest = canonical(evidence)
    with closing(sqlite3.connect(path)) as ledger:
        ledger.execute('''CREATE TABLE IF NOT EXISTS opening (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            deposit_id TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, evidence TEXT NOT NULL
        )''')
        with ledger:
            ledger.execute('BEGIN IMMEDIATE')
            existing = ledger.execute('SELECT digest FROM opening WHERE singleton = 1').fetchone()
            if existing is not None and existing[0] != digest:
                raise ValueError('opening_already_sealed_with_different_evidence')
            if existing is None:
                ledger.execute('INSERT INTO opening VALUES (1, ?, ?, ?)',
                               (transfer_key, digest, json.dumps(evidence, sort_keys=True)))
    return digest
