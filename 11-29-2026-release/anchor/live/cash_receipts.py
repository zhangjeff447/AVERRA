"""Read explicitly reviewed brokerage receipts for an identified account."""
from hashlib import sha256
import json
import sqlite3

from paper_forward import identity, shares, timestamp


def import_receipt(db, record, evidence, *, account_hash, checked_at):
    """Import a normalized entry transcribed from a checked brokerage record."""
    event = dict(record['event'])
    event_id = identity(event.get('id'))
    amount = shares(event['net_amount']) * 100
    if (record['account_hash'] != account_hash or not evidence or amount <= 0
            or amount != amount.to_integral_value() or event['kind'] not in ('DEPOSIT', 'DIVIDEND')
            or event.get('currency') != 'USD' or event['status'] != 'completed'
            or event.get('source') != 'broker' or timestamp(event['received_at']) > checked_at):
        raise ValueError('invalid_reviewed_brokerage_receipt')
    if event['kind'] == 'DIVIDEND':
        identity(event.get('symbol'))
    else:
        event.pop('symbol', None)
    db.execute('''CREATE TABLE IF NOT EXISTS anchor_cash_receipts (
        account TEXT NOT NULL, event_id TEXT NOT NULL, event TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
        PRIMARY KEY(account,event_id))''')
    encoded = json.dumps(event, sort_keys=True)
    with db:
        db.execute('BEGIN IMMEDIATE')
        prior = db.execute('SELECT event FROM anchor_cash_receipts WHERE account=? AND event_id=?',
                           (account_hash, event_id)).fetchone()
        if prior and prior[0] != encoded:
            raise ValueError('conflicting_reviewed_brokerage_receipt')
        db.execute('INSERT OR IGNORE INTO anchor_cash_receipts VALUES (?,?,?,?)',
                   (account_hash, event_id, encoded, sha256(evidence).hexdigest()))


def cash_history(db, account_hash, broker_events):
    if broker_events is not None and not isinstance(broker_events, list):
        raise ValueError('cash_event_history_invalid')
    events = list(broker_events or ())
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_cash_receipts' AND type='table'").fetchone():
        events.extend(json.loads(row[0]) for row in db.execute(
            'SELECT event FROM anchor_cash_receipts WHERE account=?', (account_hash,)))
    for index, event in enumerate(events):
        normalized = dict(event, currency=event.get('currency', 'USD'))
        if normalized.get('symbol') is None:
            normalized.pop('symbol', None)
        events[index] = normalized
    return events


def record_opening_month(db, account_hash, month, ordinary_cents, regime, evidence):
    """Record checked ordinary deposits through the opening cutoff, excluding the exception."""
    from cash_flow import CORE_REGIMES
    from paper_forward import cents

    if regime not in CORE_REGIMES or not evidence:
        raise ValueError('opening_month_evidence_required')
    row = (cents(ordinary_cents), regime)
    db.execute('''CREATE TABLE IF NOT EXISTS anchor_opening_month (
        account TEXT NOT NULL, month TEXT NOT NULL, ordinary_cents INTEGER NOT NULL,
        regime TEXT NOT NULL, evidence_sha256 TEXT NOT NULL, PRIMARY KEY(account,month))''')
    with db:
        db.execute('BEGIN IMMEDIATE')
        old = opening_month(db, account_hash, month)
        if old and old != row:
            raise ValueError('conflicting_opening_month_evidence')
        db.execute('INSERT OR IGNORE INTO anchor_opening_month VALUES (?,?,?,?,?)',
                   (account_hash, month, *row, sha256(evidence).hexdigest()))


def opening_month(db, account_hash, month):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_opening_month' AND type='table'").fetchone():
        return db.execute('SELECT ordinary_cents,regime FROM anchor_opening_month WHERE account=? AND month=?',
                          (account_hash, month)).fetchone()
