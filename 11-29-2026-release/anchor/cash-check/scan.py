"""Read Anchor accounts on the exchange clock and preserve one private receipt per slot."""
from contextlib import closing
from datetime import datetime, time, timedelta
from decimal import Decimal
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

import exchange_calendars as xc

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parents[1]
STATE=PROJECT/'state/quant-anchor-live'
OUT=PROJECT/'state/anchor-cash-check'
sys.path[:0]=[str(HERE.parent/'quant-anchor-live-20261124'),str(PROJECT/'production/etf-return-first/agent')]
from anchor_broker import AnchorNativeAdapter,AnchorBroker
from anchor_cycle import reconciled_books, failure_details
from cash_receipts import cash_history
from live_service import verified_manifest
from paper_forward import ET,canonical,timestamp
from sale_credit import booked_order_cap, settled_order_cap

CAL=xc.get_calendar('XNYS')

def slot(now):
    now=now.astimezone(ET)
    day=now.date().isoformat()
    if not CAL.is_session(day):
        return None
    opened,closed=(x(day).to_pydatetime().astimezone(ET) for x in (CAL.session_open,CAL.session_close))
    targets=(('OPEN',opened),('MIDDAY',datetime.combine(now.date(),time(12),ET)),
             ('1400',datetime.combine(now.date(),time(14),ET)))
    return next((name for name,at in targets if opened<=at<=now<min(closed,at+timedelta(minutes=5))),None)

def ro(path):
    return closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5))

def snapshot():
    config=json.loads((PROJECT/'production/etf-return-first/config/runtime.json').read_text())
    if config['account_hash']!=verified_manifest()['account_hash']:
        raise ValueError('configured_live_account_changed')
    with TemporaryDirectory(prefix='anchor-cash-read-') as scratch:
        broker=AnchorBroker(AnchorNativeAdapter(scratch,config['credential_config']),
                            expected_account_hash=config['account_hash'])
        return broker.read_close()

def deposit_check(reported, events):
    expected = Decimal(reported['amount_cents']) / 100
    matches = {event['id'] for event in events if event.get('kind') == 'DEPOSIT'
               and event.get('source') == 'broker' and event.get('status') == 'completed'
               and event.get('currency', 'USD') == 'USD' and Decimal(event['net_amount']) == expected
               and timestamp(event['received_at']).astimezone(ET).date().isoformat() == reported['session']}
    status = ('MATCHED_COMPLETED_DEPOSIT' if len(matches) == 1 else
              'AMBIGUOUS_COMPLETED_DEPOSIT' if matches else 'AWAITING_BROKER_RECORD')
    return {'session': reported['session'], 'amount_cents': reported['amount_cents'], 'status': status}


def summarize(snap):
    at=timestamp(snap['as_of'])
    result=dict(checked_at=at.astimezone(ET).isoformat(),mode='READ_ONLY',
                transfer_history='AVAILABLE' if snap['external_cash_events'] is not None else 'NOT_EXPOSED',
                unleveraged_buying_power=snap['funds']['unleveraged'],
                broker_cash=snap['funds']['cash'],unsettled=snap['funds']['unsettled'],
                eligible_settled_cash=snap['funds']['safe_settled_cash'])
    try:
        with ro(STATE/'opening.sqlite') as db:
            digest,evidence=db.execute('select digest,evidence from opening where singleton=1').fetchone()
        opening=json.loads(evidence)
        if canonical(opening)!=digest or opening['account_hash']!=snap['account_hash']:
            raise ValueError('immutable_opening_account_mismatch')
        cache=STATE/'session-frame.json'
        regimes=json.loads(cache.read_text())['frame']['regimes_by_close'] if cache.is_file() else {}
        with ro(STATE/'journal.sqlite') as db:
            pending = HERE/'deposit-pending.json'
            if pending.is_file():
                events = cash_history(db, snap['account_hash'], snap['external_cash_events'])
                result['reported_deposit'] = deposit_check(json.loads(pending.read_text()), events)
            books=reconciled_books(db,opening,snap,at,regimes,isolate_unattributed_increase=True)
        result.update(status='BOOKS_CHECKED',cash_cents=books['cash_cents'],
                      unallocated_cash_cents=books['unallocated_cash_cents'],
                      booked_order_cap_cents=booked_order_cap(books,snap),
                      order_cap_after_unallocated_cash_cents=settled_order_cap(books,snap))
    except Exception as exc:
        result.update(status='RECONCILIATION_UNAVAILABLE',**failure_details(exc))
    return result

def previous_buying_power():
    latest = None
    for path in OUT.glob('*.json'):
        try:
            row = json.loads(path.read_text())
            if 'unleveraged_buying_power' in row:
                candidate = (timestamp(row['checked_at']), Decimal(row['unleveraged_buying_power']))
                latest = max(latest, candidate) if latest is not None else candidate
        except (OSError, ValueError, KeyError, ArithmeticError):
            continue
    return latest[1] if latest is not None else None


def check_funds():
    previous = previous_buying_power()
    snap = snapshot()
    observed = Decimal(snap['funds']['unleveraged'])
    changed = previous is not None and observed != previous
    # Pull history again after observing the change. The first read fetched it before the balance.
    if changed:
        snap = snapshot()
    row = summarize(snap)
    row.update(buying_power_changed=changed if previous is not None else None,
               previous_buying_power=str(previous) if previous is not None else None,
               first_observed_buying_power=str(observed),
               order_history='REREAD_AFTER_CHANGE' if changed else 'CHECKED')
    return row

def main():
    now=datetime.now(ET)
    check_only=sys.argv[1:]==['--check-now']
    name='VERIFY' if check_only else slot(now)
    if not name:
        return
    OUT.mkdir(mode=0o700,exist_ok=True)
    p=OUT/('verification.json' if check_only else f'{now.date()}-{name}.json')
    with (OUT/'scan.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if p.is_file() and not check_only:
            return
        try:
            row=check_funds()
        except Exception as exc:
            row=dict(status='BROKER_READ_FAILED',mode='READ_ONLY',checked_at=datetime.now(ET).isoformat(),
                     **failure_details(exc))
        row.update(session=now.date().isoformat(),slot=name)
        temp=p.with_suffix('.tmp')
        fd=os.open(temp,os.O_CREAT|os.O_TRUNC|os.O_WRONLY,0o600)
        with os.fdopen(fd,'w') as f:
            json.dump(row,f,indent=2)
            f.write('\n')
        temp.replace(p)
        print(json.dumps({k:row[k] for k in ('session','slot','status')}))

if __name__=='__main__':
    main()
