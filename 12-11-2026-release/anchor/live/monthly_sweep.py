"""Persist the frozen monthly transfer before releasing it to the core sleeve."""
from contextlib import closing
from decimal import Decimal
import sqlite3

import exchange_calendars

from paper_forward import ET, TRACKS, cents, identity, timestamp, transfer_rule


def record_sweep(path, events, books, *, regime, opening_at, at, t0_used_cents):
    cal = exchange_calendars.get_calendar('XNYS')
    day = at.astimezone(ET).date().isoformat()
    if not cal.is_session(day) or at < cal.session_close(day) or books.get('unallocated_cash_cents'):
        return 0
    if regime not in ('RISK_ON', 'STRONG_BULL'):
        return 0
    deposits = []
    for event in events or ():
        when = timestamp(event['received_at'])
        if opening_at < when <= at and when.astimezone(ET).strftime('%Y-%m') == day[:7] and (
            event['kind'], event['source'], event['status']
        ) == ('DEPOSIT', 'broker', 'completed'):
            deposits.append((when, identity(event.get('id'))))
    if not deposits:
        return 0
    first_time, first_id = min(deposits)
    if first_time.astimezone(ET).date().isoformat() != day:
        return 0
    amount = round(transfer_rule()(TRACKS[0], regime, cents(books['cash_cents']['QUANT'])/100,
                                   cents(t0_used_cents)/100)*100)
    if not amount:
        return 0
    release = cal.session_open(cal.next_session(day)).to_pydatetime()
    with closing(sqlite3.connect(path)) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS anchor_sweeps (
            month TEXT PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, amount_cents INTEGER NOT NULL,
            reserved_at TEXT NOT NULL, release_at TEXT NOT NULL
        )''')
        with db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT event_id,amount_cents FROM anchor_sweeps WHERE month=?',(day[:7],)).fetchone()
            if previous:
                if previous[0] != first_id:
                    raise ValueError('monthly_sweep_funding_identity_changed')
                return previous[1]
            db.execute('INSERT INTO anchor_sweeps VALUES (?,?,?,?,?)',
                       (day[:7],first_id,amount,at.isoformat(),release.isoformat()))
    return amount


def sweep_credits(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_sweeps' AND type='table'").fetchone():
        return []
    result = []
    for amount, reserved, release in db.execute('SELECT amount_cents,reserved_at,release_at FROM anchor_sweeps'):
        value = Decimal(cents(amount)) / 100
        result.append((timestamp(reserved), Decimal(0), -value))
        result.append((timestamp(release), value, Decimal(0)))
    return result
