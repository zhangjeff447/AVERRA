"""Connect a verified session frame and durable state to Anchor's minute loop."""
from contextlib import closing
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import sleep

from anchor_broker import AnchorBroker, AnchorNativeAdapter
from anchor_cycle import cycle, reconciled_books, run_session
from daily_inputs import fetch_inputs
from native_order import TERMINAL
from paper_forward import ET, canonical, timestamp
from quant_plan import advance_risk
from session_frame import compile_frame, fetch_moomoo_confirmed_opening
from strategy_b.policy import load_policy

import exchange_calendars


def read_state(path, statement, params=()):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)) as db:
        result = db.execute(statement,params).fetchone()
    if result is None:
        raise ValueError('verified_session_baseline_missing')
    return result


def prepare(broker, ledger, daily, risk, opening, now, *, isolate_cash=False):
    calendar = exchange_calendars.get_calendar('XNYS')
    day = now.astimezone(ET).date().isoformat()
    if not calendar.is_session(day) or not calendar.session_open(day) <= now < calendar.session_close(day):
        raise ValueError('session_runner_outside_market')
    symbols = {item['symbol'] for item in daily['basket']}
    evidence = {}
    marks = fetch_moomoo_confirmed_opening(broker,symbols,calendar.session_open(day).to_pydatetime(),now,
                                           sip_fallback=True,evidence=evidence)
    snapshot = broker.read(symbols)
    now = max(now, timestamp(snapshot['as_of']))
    if not snapshot['complete_orders'] or snapshot['pending_approvals'] or any(
            o['state'] not in TERMINAL for o in snapshot['orders']):
        raise ValueError('session_runner_unresolved_broker_order')
    with closing(sqlite3.connect(ledger)) as db:
        books = reconciled_books(db,opening,snapshot,now,daily.get('regimes_by_close'),
                                 isolate_unattributed_increase=isolate_cash)
    if set(marks) != symbols:
        return None, evidence
    active_risk = advance_risk(risk,day,daily.get('recovery_streak',0),flat=not books['positions']['QUANT'],
                               proceeds_clear=not books['unsettled_sale_cash_cents'] and not books['unallocated_cash_cents'],
                               cal=calendar)
    if active_risk.get('stage') != risk.get('stage') or risk.get('target_month') != day[:7]:
        active_risk['refresh_targets'] = True
    frame = compile_frame(daily,active_risk,books,marks,now,cost_bps=10)
    frame['session_risk'] = {k:active_risk[k] for k in ('stage','paused','resume_day','cycle_peak') if k in active_risk}
    frame['session_risk']['target_month'] = day[:7]
    frame['session_risk']['targets'] = frame['targets']
    return frame, evidence


def serve_verified_session(ledger, broker, opening, frame, policy, record, *,
                           writer=None, send_fill=None, close=None, isolate_cash=False,
                           now=lambda: datetime.now(timezone.utc), wait=sleep):
    """Use one owner for the session and the existing guarded order path for each cycle."""
    with Path(ledger).with_suffix('.session.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('anchor_session_owner_already_running') from None
        run_session(ledger,broker,opening,lambda _:frame,policy,record,writer=writer,
                    send_fill=send_fill,isolate_cash=isolate_cash,now=now,wait=wait)
        if close is not None:
            from session_close import completed_session
            return completed_session(ledger,close['risk_path'],broker,opening,frame,
                                     close['previous'],close['official_closes'](),now())


def cli():
    import argparse
    parser = argparse.ArgumentParser(description='Run an independent read-only Anchor session cycle')
    parser.add_argument('--opening', required=True, type=Path)
    parser.add_argument('--risk', required=True, type=Path)
    parser.add_argument('--observe-session', action='store_true')
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    config = json.loads((here.parents[1]/'production/etf-return-first/config/runtime.json').read_text())
    digest, payload = read_state(args.opening,'SELECT digest,evidence FROM opening WHERE singleton=1')
    opening = json.loads(payload)
    if canonical(opening) != digest or opening['account_hash'] != config['account_hash']:
        raise ValueError('opening_seal_or_account_changed')
    start = datetime.now(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    session = start.date().isoformat()
    prior = cal.previous_session(session).date().isoformat()
    risk = json.loads(read_state(args.risk,'SELECT state FROM risk_checkpoints WHERE session=?',(prior,))[0])
    daily = fetch_inputs(session,json.loads((here/'market-recheck-20261123.json').read_text()),start)
    with TemporaryDirectory(prefix='anchor-session-read-') as tmp:
        broker = AnchorBroker(AnchorNativeAdapter(tmp,config['credential_config']),expected_account_hash=config['account_hash'])
        if not broker.verify_order_schema():
            raise ValueError('broker_order_schema_unverified')
        ledger = Path(tmp)/'read-only.sqlite'
        frame, evidence = prepare(broker,ledger,daily,risk,opening,datetime.now(ET))
        result = (cycle(ledger,broker,opening,frame,load_policy()) if frame
                  else {'status':'OPENING_SOURCE_CONFLICT_OR_MISSING'})
        print(json.dumps(dict(observed_at=datetime.now(ET).isoformat(),opening_sources=evidence,
                              decision=result,broker_order_calls=0)),flush=True)
        if args.observe_session and frame:
            def record(tick, decision):
                print(json.dumps(dict(tick=tick.isoformat(),decision=decision,broker_order_calls=0)),flush=True)
            serve_verified_session(ledger,broker,opening,frame,load_policy(),record)


if __name__ == '__main__':
    cli()
