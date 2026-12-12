"""Run the Anchor strategy with its own ledger and a single local service owner."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import sleep

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
AGENT = PROJECT/'production/etf-return-first/agent'
sys.path.insert(0,str(AGENT))

import exchange_calendars
from anchor_broker import AnchorBroker, AnchorNativeAdapter
from anchor_cycle import cycle, failure_details, open_intent
from daily_inputs import alpaca_pages, completed_bars, fetch_inputs
from entry_observation import capture
from en1_shadow import capture as capture_en1
from state_backup import capture as capture_backup
from native_notifications import bind_telegram_sender, deliver_pending_fills, poll_manual_fills
from paper_forward import CORE, ET, canonical
from session_close import completed_session
from session_runner import prepare, read_state, serve_verified_session
from strategy_b.policy import load_policy


def atomic_json(path, value):
    temp = path.with_suffix('.tmp')
    with temp.open('w') as stream:
        json.dump(value,stream,indent=2)
        stream.write('\n')
    temp.replace(path)


def verified_manifest():
    local = json.loads((HERE/'live-release.json').read_text())
    for name,expected in local['code'].items():
        path = PROJECT/name
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('installed_anchor_release_hash_mismatch:'+name)
    return local


def fresh_writer(bind):
    """Bind a new broker write connection at the start of every order (its review), so an order never
    uses a connection that sat idle since the session began. Submit reuses the review's connection."""
    current = {}

    def writer(tool, params):
        if tool == 'review_equity_order' or 'writer' not in current:
            current['writer'] = bind()
        return current['writer'](tool, params)
    return writer


def record_failure(state, exc):
    # Same envelope as minute records (tick, decision) so every reader of cycles.jsonl can skip it safely.
    now = datetime.now(ET)
    event = dict(mode='LIVE', status='SESSION_FAILURE', checked_at=datetime.now(timezone.utc).isoformat(),
                 tick=now.replace(second=0, microsecond=0).isoformat(), decision=dict(status='SESSION_FAILURE'),
                 **failure_details(exc))
    try:
        with (state/'cycles.jsonl').open('a') as stream:
            print(json.dumps(event), file=stream, flush=True)
        print('session failure:', event['error_type'], event.get('at', ''), file=sys.stderr, flush=True)
    except OSError:
        pass


def opening_and_risk(state, account, prior):
    digest, payload = read_state(state/'opening.sqlite','SELECT digest,evidence FROM opening WHERE singleton=1')
    opening = json.loads(payload)
    if canonical(opening) != digest or opening['account_hash'] != account:
        raise ValueError('immutable_opening_account_mismatch')
    risk = json.loads(read_state(state/'risk.sqlite','SELECT state FROM risk_checkpoints WHERE session=?',(prior,))[0])
    return opening,risk


def closing_marks(day, symbols, now):
    if not symbols:
        return {}
    start = datetime.fromisoformat(day).replace(tzinfo=ET)
    close = exchange_calendars.get_calendar('XNYS').session_close(day).to_pydatetime().astimezone(ET)
    end = min(now, close)
    marks = {}
    # The user's own (OUTSIDE) symbols may lack bars; only QUANT symbols are required later.
    for batch in ([sorted(symbols)] + [[s] for s in sorted(symbols)]):
        if all(s in marks for s in batch):
            continue
        try:
            rows,_ = alpaca_pages(batch,start,end,adjustment='raw')
            selected = completed_bars(rows,batch,[day])
        except Exception:
            continue
        marks.update({s:{'session':day,'close':selected[s][day]['c']} for s in batch})
    return marks


def start_session(broker, ledger, daily, risk, opening, now):
    with closing(sqlite3.connect(ledger)) as db:
        pending = open_intent(db)
    if pending:
        if pending[1] == 'RESERVED':
            snapshot = broker.read(())
            if snapshot['complete_orders'] and not any(order.get('ref_id') == pending[0] for order in snapshot['orders']):
                with closing(sqlite3.connect(ledger)) as db, db:
                    db.execute("UPDATE native_intents SET state='REJECTED_BEFORE_SUBMIT' WHERE ref=? AND state='RESERVED'",
                               (pending[0],))
                return None,{'pending_reconciliation':'RECOVERED_PRE_SUBMIT_RESERVATION'}
        # Restart recovery is read-only until the original reference is resolved.
        result = cycle(ledger,broker,opening,daily,load_policy(),isolate_unattributed_increase=True)
        return None,{'pending_reconciliation':result['status']}
    return prepare(broker,ledger,daily,risk,opening,now,isolate_cash=True)


def run(state, launch, *, preflight=False):
    cal = exchange_calendars.get_calendar('XNYS')
    config = json.loads((PROJECT/'production/etf-return-first/config/runtime.json').read_text())
    if config['account_hash'] != launch['account_hash']:
        raise ValueError('configured_live_account_changed')
    ledger = state/'journal.sqlite'
    now = datetime.now(ET)
    day = now.date().isoformat()
    if not cal.is_session(day) or not cal.session_open(day) <= now < cal.session_close(day):
        if preflight:
            raise ValueError('live_preflight_requires_regular_session')
        return {'status':'MARKET_CLOSED'}
    prior = cal.previous_session(day).date().isoformat()
    opening,risk = opening_and_risk(state,launch['account_hash'],prior)
    daily = fetch_inputs(day,json.loads((HERE/'market-recheck-20261123.json').read_text()),now)
    policy = load_policy()
    with TemporaryDirectory(prefix='anchor-mcp-local-') as scratch:
        adapter = AnchorNativeAdapter(scratch,config['credential_config'])
        broker = AnchorBroker(adapter,expected_account_hash=config['account_hash'])
        if not broker.verify_order_schema():
            raise ValueError('native_schema_unverified')
        frame,evidence = start_session(broker,ledger,daily,risk,opening,datetime.now(ET))
        if preflight:
            if frame is None:
                return {'status':'WAIT_DATA','opening_sources':evidence}
            plan = cycle(ledger,broker,opening,frame,policy,isolate_unattributed_increase=True)
            bind_telegram_sender(broker)  # Validate the existing sender configuration without sending a message.
            return {'status':'PASS','opening_sources':evidence,'current_decision':plan,'broker_order_calls':0,
                    'checked_at':datetime.now(ET).isoformat(),'release_id':launch['release_id']}
        if frame is None:
            return {'status':'WAIT_DATA','opening_sources':evidence}
        sender = bind_telegram_sender(broker)
        native_writer = fresh_writer(lambda: adapter.bind_order_writer(launch['account_hash']))

        def writer(tool, params):
            if (state/'enabled').read_text().strip() != launch['release_id']:
                raise PermissionError('live_activation_marker_changed')
            verified_manifest()
            return native_writer(tool,params)

        persisted = state/'session-frame.json'
        if persisted.is_file():
            cached = json.loads(persisted.read_text())
            if cached['day'] == day and cached['frame']['targets'] != frame['targets']:
                raise ValueError('session_target_changed_on_restart')
        atomic_json(persisted,dict(day=day,frame=frame))

        def record(tick, result):
            event = dict(mode='LIVE',entry_observation_schema=1,status=result['status'],broker_writes_enabled=True,
                         checked_at=datetime.now(timezone.utc).isoformat(),tick=tick.isoformat())
            atomic_json(Path(launch['health_path']),event)
            with (state/'cycles.jsonl').open('a') as stream:
                print(json.dumps(dict(event,decision=result)),file=stream,flush=True)

        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        stop = Event()
        def monitor():
            while not stop.is_set():
                manual_notification_check(state, launch)
                stop.wait(120)

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(monitor)
            try:
                serve_verified_session(ledger,broker,opening,frame,policy,record,writer=writer,send_fill=sender,isolate_cash=True)
            finally:
                stop.set()
    return {'status':'REGULAR_SESSION_ENDED'}


def finish_day(state, launch):
    now = datetime.now(ET)
    day = now.date().isoformat()
    cal = exchange_calendars.get_calendar('XNYS')
    path = state/'session-frame.json'
    if not path.exists() or not cal.is_session(day) or now < cal.session_close(day)+timedelta(minutes=20):
        return
    cached = json.loads(path.read_text())
    if cached['day'] != day:
        return
    risk_db = state/'risk.sqlite'
    with closing(sqlite3.connect(risk_db)) as db:
        if db.execute('SELECT 1 FROM risk_checkpoints WHERE session=?',(day,)).fetchone():
            return
    prior = cal.previous_session(day).date().isoformat()
    opening,risk = opening_and_risk(state,launch['account_hash'],prior)
    config = json.loads((PROJECT/'production/etf-return-first/config/runtime.json').read_text())
    with TemporaryDirectory(prefix='anchor-close-local-') as scratch:
        adapter = AnchorNativeAdapter(scratch,config['credential_config'])
        broker = AnchorBroker(adapter,expected_account_hash=launch['account_hash'])
        snapshot = broker.read_close()
        symbols = set(snapshot['positions'])-CORE
        marks = closing_marks(day,symbols,datetime.now(ET))
        result = completed_session(state/'journal.sqlite',risk_db,broker,opening,cached['frame'],risk,marks,
                                   datetime.now(ET),snapshot=snapshot)
        atomic_json(state/'close-health.json',dict(session=day,status='POSTED',valued_through=result['valued_through'],
                    checked_at=datetime.now(timezone.utc).isoformat(),
                    cash_history='AVAILABLE' if snapshot['external_cash_events'] is not None else 'NOT_EXPOSED'))
        deliver_pending_fills(state/'journal.sqlite',bind_telegram_sender(broker))


def manual_notification_check(state, launch):
    report = state/'manual-notification-health.json'
    now = datetime.now(timezone.utc)
    if report.exists():
        checked = datetime.fromisoformat(json.loads(report.read_text())['checked_at'])
        if now - checked < timedelta(minutes=2):
            return
    try:
        config = json.loads((PROJECT/'production/etf-return-first/config/runtime.json').read_text())
        if config['account_hash'] != launch['account_hash']:
            raise ValueError('configured_live_account_changed')
        with TemporaryDirectory(prefix='anchor-manual-read-') as scratch:
            adapter = AnchorNativeAdapter(scratch, config['credential_config'])
            broker = AnchorBroker(adapter, expected_account_hash=launch['account_hash'])
            # 只提醒最近 7 天的手动成交（已发过的按成交编号去重，不会重复）。
            since = max(datetime(2026, 11, 25, tzinfo=ET), datetime.now(ET) - timedelta(days=7))
            status = poll_manual_fills(broker, state/'manual-notification.sqlite', since)
    except Exception as exc:
        status = {'poll': type(exc).__name__}
    atomic_json(report, {'checked_at': now.isoformat(), 'sources': status})


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path,required=True)
    parser.add_argument('--preflight',action='store_true')
    args = parser.parse_args()
    state = args.state.resolve()
    launch = verified_manifest()
    if args.preflight:
        print(json.dumps(run(state,launch,preflight=True)),flush=True)
        return
    if not (state/'enabled').is_file() or (state/'enabled').read_text().strip() != launch['release_id']:
        raise ValueError('live_activation_marker_missing')
    with (state/'daemon.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            result = {}
            try:
                verified_manifest()
                if (state/'enabled').read_text().strip() != launch['release_id']:
                    raise ValueError('live_activation_marker_changed')
                result = run(state,launch)
                try:
                    finish_day(state,launch)
                except Exception as exc:
                    atomic_json(state/'close-failure.json', {
                        'session': datetime.now(ET).date().isoformat(),
                        'checked_at': datetime.now(timezone.utc).isoformat(),
                        **failure_details(exc),
                    })
                    raise
            except Exception as exc:
                result = {'status':'WAIT_VALIDATION','reason':type(exc).__name__}
                if isinstance(exc,ValueError):
                    result['reason'] = str(exc)
                # 2026-11-30: keep a durable trace of every session-level failure (type and code location
                # only; the health file alone is overwritten on the next loop).
                record_failure(state, exc)
            atomic_json(Path(launch['health_path']),dict(result,mode='LIVE',broker_writes_enabled=True,
                                                        checked_at=datetime.now(timezone.utc).isoformat()))
            if result['status']=='MARKET_CLOSED':
                try:
                    capture(state,datetime.now(ET),atomic_json)
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    print('entry observation unavailable:',type(exc).__name__,file=sys.stderr,flush=True)
                try:
                    capture_en1(state,datetime.now(ET),atomic_json)
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    print('EN1 shadow unavailable:',type(exc).__name__,file=sys.stderr,flush=True)
                try:
                    capture_backup(state,datetime.now(ET),atomic_json)
                except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                    print('state backup unavailable:',type(exc).__name__,file=sys.stderr,flush=True)
            manual_notification_check(state, launch)
            sleep(25 if result['status'].startswith('WAIT') else 55)


if __name__ == '__main__':
    main()
