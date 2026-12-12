"""One-time November 24 opening verification with read-only adapters."""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import sleep

import exchange_calendars

from anchor_broker import AnchorBroker, AnchorNativeAdapter
from anchor_cycle import cycle
from daily_inputs import fetch_inputs
from paper_forward import ET, canonical
from research_context import render_context
from session_frame import compile_frame, fetch_moomoo_confirmed_opening, prepare_opening_authorization
from strategy_b.policy import load_policy


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
PROJECT = WORK.parent
PRIOR = WORK / 'quant-anchor-forward-repair-20261123'
OBSERVATION = PRIOR / 'natural-observation-20261123-140033'
DAY = '2026-11-24'


def sealed_row(path, sql, params=()):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        row = db.execute(sql, params).fetchone()
    if row is None:
        raise ValueError('prior_receipt_missing')
    return row


def prepared_baseline(previous):
    manifest = json.loads((HERE/'sandbox-release.json').read_text())
    for name, expected in manifest['artifacts'].items():
        if sha256((WORK/name).read_bytes()).hexdigest() != expected:
            raise ValueError('sandboxed_code_changed')
    if sha256((PROJECT/'production/etf-return-first/agent/strategy_b/policy.json').read_bytes()).hexdigest() != manifest['policy_sha256']:
        raise ValueError('core_policy_changed')
    events = [json.loads(line) for line in (OBSERVATION/'events.jsonl').read_text().splitlines()]
    samples = [event for event in events if event['event'] == 'INTRADAY_READONLY']
    stamps = sorted({datetime.fromisoformat(event['sample_at']) for event in samples})
    if (not stamps or len(stamps) != len(samples) or stamps[-1].strftime('%Y-%m-%d %H:%M') != previous+' 15:55'
            or any(b-a != timedelta(minutes=5) for a,b in zip(stamps,stamps[1:]))
            or any(event.get('broker_writes', 0) for event in events)
            or not any(event['event'] == 'CLOSE_CHECKPOINT_RECORDED' and event['session'] == previous for event in events)):
        raise ValueError('prior_natural_observation_incomplete')
    risk = json.loads(sealed_row(OBSERVATION/'risk.sqlite',
                                'SELECT state FROM risk_checkpoints WHERE session=?', (previous,))[0])
    digest, payload = sealed_row(PRIOR/'private-receipt-20261123/paper-opening.sqlite',
                                 'SELECT digest,evidence FROM opening WHERE singleton=1')
    opening = json.loads(payload)
    if canonical(opening) != digest or opening['opening_snapshot']['books']['QUANT']['cash_cents'] != 8638:
        raise ValueError('opening_evidence_changed')
    return opening, risk, len(stamps)


def main():
    now = datetime.now(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    if not cal.is_session(DAY) or now.date().isoformat() != DAY:
        raise ValueError('wrong_opening_verification_day')
    opened = cal.session_open(DAY).to_pydatetime()
    deadline = opened + timedelta(minutes=5)
    if not opened-timedelta(minutes=5) <= now < deadline:
        raise ValueError('outside_authorized_opening_verification_window')
    previous = cal.previous_session(DAY).date().isoformat()
    opening, risk, samples = prepared_baseline(previous)
    cfg = json.loads((PROJECT/'production/etf-return-first/config/runtime.json').read_text())
    if opening['account_hash'] != cfg['account_hash']:
        raise ValueError('opening_account_binding_changed')
    daily = fetch_inputs(DAY,json.loads((HERE/'market-recheck-20261123.json').read_text()),now)
    symbols = {row['symbol'] for row in daily['basket']}
    with TemporaryDirectory(prefix='anchor-opening-readonly-') as tmp:
        broker = AnchorBroker(AnchorNativeAdapter(tmp,cfg['credential_config']),expected_account_hash=cfg['account_hash'])
        if not broker.verify_order_schema():
            raise ValueError('broker_order_schema_unverified')
        prepare_opening_authorization(datetime.now(ET))
        while datetime.now(ET) < opened + timedelta(minutes=2):
            sleep(2)
        evidence = {}
        marks = fetch_moomoo_confirmed_opening(broker,symbols,opened,datetime.now(ET),
                                                refresh_quote_token=False,sip_fallback=True,evidence=evidence)
        print(json.dumps(dict(observed_at=datetime.now(ET).isoformat(),opening_sources=evidence,
                              paired=len(marks),expected=len(symbols)),ensure_ascii=False),flush=True)
        current = broker.read(symbols)
        if current['pending_approvals'] or not current['complete_orders']:
            raise ValueError('unverified_opening_orders')
        from native_order import TERMINAL
        if any(order['state'] not in TERMINAL for order in current['orders']):
            raise ValueError('unresolved_opening_order')
        if set(marks) != symbols or datetime.now(ET) >= deadline:
            raise ValueError('opening_marks_incomplete_or_late')
        at = datetime.now(ET)
        books = {'positions': {name:row['positions'] for name,row in opening['opening_snapshot']['books'].items()}}
        frame = compile_frame(daily,risk,books,marks,at,cost_bps=10)
        result = cycle(Path(tmp)/'candidate.sqlite',broker,opening,frame,load_policy())
    at = datetime.now(ET)
    if at >= deadline or result.get('orders', 0) or result.get('unallocated_cash_cents', 0):
        raise ValueError('opening_check_late_or_inconsistent')
    print(json.dumps(dict(opening_data_and_account='PASS', actual_finish=at.isoformat(),
                          previous_session=previous, prior_samples=samples, paired=len(marks),
                          result=result, broker_writes=0, production_install=False,
                          research_context=render_context(HERE/'research-context-snapshot.json',as_of=DAY)),
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
