"""The owner's single authorized retry of a proved-unsubmitted 10:05 plan."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL_RUN = '20261008T140505471035Z'


def run():
    from config.unified import load_config
    from tools.ops_utils import acquire_lock, release_lock, atomic_write_json, append_jsonl
    from tools.robinhood_runtime import TradingRuntime, _is_regular_market_time
    from strategies.qqq_smh_agent.score_dynamic_v1 import select_one_for_existing_executor, decimal, FRESH_PLAN_AMOUNT_TOLERANCE
    from tools.telegram_templates import format_v1_execution
    now = datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo('America/New_York'))
    config, effective = load_config()
    if (config.operation_mode != 'LIVE_TRADING' or local.date().isoformat() != '2026-10-08'
            or not _is_regular_market_time(now) or (local.hour, local.minute) >= (12,30)):
        raise RuntimeError('authorized_one_time_window_closed')
    lock = acquire_lock(ROOT/'state/live_cycle.lock')
    if lock is None:
        raise RuntimeError('production_cycle_lock_held')
    marker = ROOT/'state/user_authorized_1005_catchup_20261008.json'
    runtime = None
    record = {'original_run_id': ORIGINAL_RUN, 'authorization': 'USER_REQUEST_SAME_SCORE_WITHIN_5_USD',
              'started_at': now.isoformat(), 'status': 'CLAIMED_OR_UNKNOWN', 'broker_writes': 0}
    try:
        with marker.open('x') as output:
            json.dump(record, output, indent=2)
        original = next(json.loads(line) for line in (ROOT/'logs/launchd_stdout.log').read_text().splitlines()
                        if json.loads(line).get('run_id') == ORIGINAL_RUN)
        assert original['result']['live'] == {'status':'blocked','reason':'PLAN_INVALIDATED_BY_FRESH_SNAPSHOT'}
        os.environ['QQQ_AGENT_RUN_ID'] = 'authorized-catchup-' + now.strftime('%Y%m%dT%H%M%S%fZ')
        runtime = TradingRuntime()
        prior = runtime.v1_store.db.execute('SELECT * FROM intents WHERE run_id=?',(ORIGINAL_RUN,)).fetchall()
        assert len(prior)==1 and prior[0]['status']=='REJECTED' and prior[0]['submit_attempts']==0
        assert prior[0]['cumulative_filled_cents']==0 and prior[0]['broker_order_id'] is None
        assert not runtime.v1_store.open_intents() and not runtime.v1_store.halt_reason()
        base = runtime.run_read_only()
        record['before_account']={k:base['snapshot'].get(k) for k in ('cash','buying_power','positions','budget_readable','errors')}
        current = base['decision'].get('score_dynamic_v1') or {}
        old = original['result']['decision']['score_dynamic_v1']
        selected = select_one_for_existing_executor(current)
        valid = (selected is not None and selected['symbol']=='QQQ'
                 and abs(decimal(selected['amount'],'amount') - decimal(old['etfs']['QQQ']['final_permitted_amount'],'amount')) <= FRESH_PLAN_AMOUNT_TOLERANCE)
        if not valid:
            result={'status':'skipped','reason':'补执行条件未满足：当前没有合格的QQQ计划，或金额变化超过$5，本次不下单'}
            runtime.notify('Authorized catchup skipped',display=format_v1_execution(result))
        else:
            result=runtime.run_live(base)['live']
            # A normal broker history read can close a fill; never repeat a write.
            if result.get('intent_id'):
                previous_status=result['status']
                snapshot=runtime.fetch_live_account_snapshot()
                result.update(audit=runtime.v1_store.audit_report(result['intent_id']))
                result['status']=result['audit']['state']
                result['filled_amount']=result['audit']['filled_amount']
                record['after_account']={k:snapshot.get(k) for k in ('cash','buying_power','positions','budget_readable','errors')}
                if result['status']=='FILLED' and previous_status!='FILLED':
                    runtime.notify('Authorized catchup fill reconciled',display=format_v1_execution(result))
        receipt=getattr(runtime.adapter,'last_telegram_result',None) or {}
        record['telegram_result']={k:receipt.get(k) for k in ('delivered','message_id','error')}
        record.update(status='COMPLETED',result=result,policy_hash=effective['policy_hash'],
                      current_scores={s:current.get('etfs',{}).get(s,{}).get('final_score') for s in ('QQQ','SMH')},
                      read_and_write_calls=runtime.adapter.transport.calls,
                      broker_writes=sum(n in {'review_equity_order','place_equity_order'} for n in runtime.adapter.transport.calls),
                      completed_at=datetime.now(timezone.utc).isoformat())
        atomic_write_json(marker,record)
        append_jsonl(ROOT/'logs/authorized_catchup.jsonl',record)
        print(json.dumps({'status':result['status'],'reason':result.get('reason'),
                          'requested_amount':result.get('requested_amount'), 'filled_amount':result.get('filled_amount'),
                          'broker_writes':record['broker_writes'],'marker':str(marker)}))
        return 0
    except FileExistsError:
        raise RuntimeError('authorized_catchup_already_claimed_no_retry')
    except BaseException as exc:
        record.update(status='BLOCKED_OR_UNKNOWN',error_type=type(exc).__name__)
        if runtime:
            record.update(read_and_write_calls=runtime.adapter.transport.calls,
                          broker_writes=sum(n in {'review_equity_order','place_equity_order'} for n in runtime.adapter.transport.calls))
        atomic_write_json(marker,record)
        raise
    finally:
        if runtime:runtime.v1_store.db.close()
        release_lock(lock)
