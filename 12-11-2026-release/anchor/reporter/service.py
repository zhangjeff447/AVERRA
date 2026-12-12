"""Native scheduled analysis and Telegram only. No broker or account imports."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent
NY=ZoneInfo('America/New_York')
sys.path.insert(0,str(ROOT/'engine/frozen'))
sys.path.insert(0,str(ROOT/'research'))
from etf.calendar import exchange
from report_calendar import scheduled
from reporting import (DETAIL_BREAK, POLYMARKET_LABEL, NY, message, failure, market_view, morning_compact,
                       valuation_lines, voo_fundamentals, with_helm, with_market_view, with_odds, with_official,
                       with_valuation)
from sender import send


def verify_package():
    manifest=json.loads((ROOT/'package-manifest.json').read_text())
    for rel,expected in manifest['files'].items():
        p=ROOT/rel
        if p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest()!=expected:
            raise ValueError('reporting_package_changed')


def connect(state):
    state=Path(state);state.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=state/'reporting.sqlite'
    db=sqlite3.connect(path,timeout=2);path.chmod(0o600)
    db.execute('CREATE TABLE IF NOT EXISTS windows(key TEXT PRIMARY KEY,status TEXT,body TEXT,delivery TEXT,message_id INTEGER,attempts INTEGER DEFAULT 0,retry_at REAL DEFAULT 0)')
    db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at TEXT,kind TEXT,key TEXT,detail TEXT)')
    db.commit();return db


def event(db,kind,key,detail):
    db.execute('INSERT INTO events(at,kind,key,detail) VALUES(?,?,?,?)',(datetime.now(timezone.utc).isoformat(),kind,key,json.dumps(detail,sort_keys=True)));db.commit()


def gate(now,config):
    if now.tzinfo is None:raise ValueError('aware_clock_required')
    local=now.astimezone(NY)
    if not config['enabled'] or local.date().isoformat()<config['start_day']:return None
    slot=scheduled(now)
    return slot if slot in config['slots'] else None


def execute_analysis(day,slot):
    from research.market_evidence import collect, records
    from research.macro_gap import records as macro_records
    from research.cross_market import records as cross_market_records
    from research.prediction_agent import execute as collect_predictions
    from research.premarket import records as premarket_records
    config=json.loads((ROOT/'config/service.json').read_text())
    predictions=None
    # 09:15 ET morning debate (2026-12-09): after the 09:00 community input capture, before the open.
    is_morning=slot==config.get('morning_slot')
    premarket=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        now=datetime.now(timezone.utc)
        prediction_task=None
        if config.get('autonomous_debate_enabled'):
            end=(datetime.fromisoformat(day+'T'+slot).replace(tzinfo=NY)+timedelta(minutes=5)).timestamp()-20
            prediction_task=pool.submit(collect_predictions,ROOT,day,slot,deadline=end)
        macro=pool.submit(macro_records,ROOT,day,now,fetch=True)
        cross_market=pool.submit(cross_market_records,ROOT,day,now,fetch_missing=True)
        premarket_task=pool.submit(premarket_records,ROOT,day,now) if is_morning else None
        try:
            market_snapshot=collect(ROOT,day,slot)
        except (OSError, ValueError, TypeError, KeyError):
            market_snapshot={}
        if prediction_task is not None:
            try:
                predictions=prediction_task.result()
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                predictions=[]
        for task in (macro,cross_market):
            try:
                task.result()
            except (OSError, ValueError, TypeError, KeyError):
                pass
        if premarket_task is not None:
            try:
                premarket=premarket_task.result()
            except Exception:
                premarket=[]
    command=[sys.executable,'-B',str(ROOT/'engine/runtime/duo_report_analysis.py'),'--day',day,'--slot',slot]
    env={k:v for k,v in os.environ.items() if k in ('PATH','LANG')}
    env.update(TZ='America/New_York',PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1')
    child=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,env=env,cwd=ROOT)
    try:out,err=child.communicate(timeout=100)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid,signal.SIGKILL);child.communicate();return dict(status='TIMEOUT')
    if child.returncode!=0:return dict(status='ANALYSIS_FAILED',returncode=child.returncode)
    try:
        result=json.loads(out)
        if result.get('status')!='ANALYZED':return dict(status='INVALID_ANALYSIS_RESULT')
        engine_state=(ROOT/'engine/state').resolve()
        paths=[Path(result[k]).resolve() for k in ('pair','review')]
        if not all(p.is_relative_to(engine_state) for p in paths):raise ValueError('report_path_outside_analysis')
        pair,review=[json.loads(p.read_text()) for p in paths]
        from engine.conclusion_review.review import digest
        if review['report_sha256']!=digest(review['report']) or review['report']['source_pair_sha256']!=digest(pair):raise ValueError('sealed_result_mismatch')
        a_evidence=records(ROOT,pair,market_snapshot)
        debate_result=None
        if config.get('autonomous_debate_enabled'):
            from integration import execute as debate_execute
            # The day's final report reuses a finished morning debate instead of debating again.
            reuse=config.get('morning_slot') if slot==max(config['slots']) else None
            debate_result=debate_execute(pair,ROOT,day,slot,sections=review['report'].get('components'),a_evidence=a_evidence,
                                         early_predictions=predictions,reuse_from=reuse,extra_b_evidence=premarket)
        incomplete=debate_result is not None and debate_result['status']=='DEBATE_INCOMPLETE'
        body=message(day,slot,pair,review,debate_result,a_evidence=a_evidence)
        if is_morning:
            try:
                from research.market_odds import payload, table
                from research.vxn_reference import reference
                from etf.calendar import previous_session
                prior=previous_session(day)
                now=datetime.now(timezone.utc)
                risk=payload(ROOT,prior,cutoff=now)
                vxn=reference(ROOT,prior,now,fetch=True)
                body=with_market_view(body,market_view(risk,premarket,vxn))
                body=morning_compact(body,table(risk,morning=True),debate_result)
            except Exception:
                pass                      # never lose the morning report over formatting
        return dict(status='DEBATE_INCOMPLETE' if incomplete else 'ANALYZED',
            body=body,data_date=result['data_date'],
            debate_status=debate_result['status'] if debate_result else 'NOT_ENABLED',
            debate_reused_from=(debate_result or {}).get('reused_from'),
            premarket_ids=[r['id'] for r in premarket],
            market_evidence_ids=[r['id'] for r in a_evidence],
            macro_pressure=(review['report'].get('components') or {}).get('macro',{}).get('assessment')=='PRESSURE',
            research_signal=debate_result['research_signal'] if debate_result else None)
    except Exception:return dict(status='INVALID_ANALYSIS_RESULT')


def deliver_pending(db,now,sender):
    for key,body,attempts,retry_at in db.execute("SELECT key,body,attempts,retry_at FROM windows WHERE delivery='PENDING' ORDER BY key").fetchall():
        if now.timestamp()<retry_at:continue
        if attempts>=3:
            db.execute("UPDATE windows SET delivery='FAILED' WHERE key=?",(key,));db.commit();continue
        db.execute("UPDATE windows SET delivery='SENDING',attempts=attempts+1 WHERE key=? AND delivery='PENDING'",(key,));db.commit()
        try:receipt=sender(body)
        except Exception as error:receipt=dict(status='UNKNOWN',reason=type(error).__name__)
        status=receipt['status']
        if status=='RETRY':
            db.execute("UPDATE windows SET delivery='PENDING',retry_at=? WHERE key=?",(now.timestamp()+receipt['retry_after'],key))
        else:db.execute('UPDATE windows SET delivery=?,message_id=? WHERE key=?',(status,receipt.get('message_id'),key))
        db.commit();event(db,'TELEGRAM_RECEIPT',key,receipt)


ODDS_MISSING=('市场概率｜待更新',)


def release_held(now,config,state,*,odds=None,sender=None,helm=None):
    """Send the held final report together with the after-close market odds (research/market_odds.py):
    as soon as that session's odds seal exists, or at config['hold_until_odds'] ET without it.
    With config['hold_for_helm'] (2026-12-10) it also waits for Helm's overall conclusion (research/helm_block.py),
    sealed right after the odds, and puts it at the top of the same message; at the deadline it goes without it."""
    until=config.get('hold_until_odds')
    if not until:return None
    day=now.astimezone(NY).date().isoformat()
    state=Path(state)
    with (state/'process.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return dict(status='BUSY_REJECTED')
        db=connect(state)
        try:
            held=db.execute("SELECT key,body FROM windows WHERE delivery='HELD' ORDER BY key").fetchall()
            retry=db.execute("SELECT 1 FROM windows WHERE delivery='PENDING' AND key LIKE ?",(day+':%',)).fetchone()
            if not held and not retry:return None
            if odds is None:
                from research.market_odds import payload, table
                from research.vxn_reference import reference
            # Injected odds without injected helm = an odds-only caller (the older tests): Helm is not waited for.
            want_helm=bool(config.get('hold_for_helm')) and (odds is None or helm is not None)
            if want_helm and helm is None:
                from research.helm_block import lines as helm
            deadline=datetime.fromisoformat(day+'T'+until).replace(tzinfo=NY)
            released=[]
            for key,body in held:
                date=key.split(':',1)[0]
                risk=payload(ROOT,date,cutoff=now) if odds is None else None
                found=table(risk) if odds is None else odds(ROOT,date)
                if found is None and key.startswith(day+':') and now<deadline:continue
                conclusion=helm(ROOT,date) if want_helm else None
                if want_helm and conclusion is None and key.startswith(day+':') and now<deadline:continue
                if risk is not None:
                    vxn=reference(ROOT,date,now,fetch=date==day)
                    body=with_market_view(body or '',market_view(risk,vxn=vxn))
                body=with_odds(body or '',found or (list(ODDS_MISSING),[]))
                if want_helm:
                    from research.helm_block import HELM_MISSING
                    body=with_helm(body,conclusion or (list(HELM_MISSING),[]))
                from research.report_tail import attach, tail_lines
                body=attach(body or '',tail_lines(ROOT,date,now))
                db.execute("UPDATE windows SET body=?,delivery='PENDING' WHERE key=? AND delivery='HELD'",(body,key));db.commit()
                event(db,'ODDS_ATTACHED' if found else 'ODDS_MISSING',key,{})
                if want_helm:event(db,'HELM_ATTACHED' if conclusion else 'HELM_MISSING',key,{})
                released.append(key)
            if released or retry:
                deliver_pending(db,now,sender or (lambda text:send(ROOT/'config/telegram.json',text)))
            return dict(status='HELD_RELEASED' if released else 'HELD_WAITING',released=released)
        finally:db.close()


def polymarket_answer(body):
    summary = (body or '').partition(DETAIL_BREAK)[0]
    return next((line.partition('｜')[2] for line in summary.splitlines()
                 if line.startswith(POLYMARKET_LABEL+'｜')),None)


def tick(now,config,state,execute=execute_analysis,sender=None):
    state=Path(state);state.mkdir(parents=True,exist_ok=True,mode=0o700)
    # The real wall gate precedes claims, market requests and credential access.
    slot=gate(now,config)
    if slot is None:return dict(status='OUTSIDE_AUTHORIZED_WINDOW',network_requests=0)
    with (state/'process.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return dict(status='BUSY_REJECTED')
        db=connect(state)
        try:
            day=now.astimezone(NY).date().isoformat();key=day+':'+slot
            # A killed/uncertain send is never repeated after restart.
            db.execute("UPDATE windows SET delivery='UNKNOWN' WHERE delivery='SENDING'")
            for interrupted_key, in db.execute("SELECT key FROM windows WHERE status='RUNNING'").fetchall():
                old_day, old_slot = interrupted_key.split(':',1)
                db.execute("UPDATE windows SET status='INTERRUPTED_NO_REPLAY',body=?,delivery='PENDING' WHERE key=?",(failure(old_day,old_slot,'INTERRUPTED_NO_REPLAY'),interrupted_key))
            db.commit()
            for old_slot in config['slots']:
                start=datetime.fromisoformat(day+'T'+old_slot).replace(tzinfo=NY)
                if now>=start+timedelta(seconds=config['window_seconds']):
                    old_key=day+':'+old_slot
                    db.execute("INSERT OR IGNORE INTO windows(key,status,body,delivery) VALUES(?,'MISSED',?,'PENDING')",(old_key,failure(day,old_slot,'MISSED')))
            claim=db.execute("INSERT OR IGNORE INTO windows(key,status,delivery) VALUES(?,'RUNNING','NOT_READY')",(key,)).rowcount;db.commit()
            if claim:
                event(db,'ANALYSIS_CLAIMED',key,dict(uid=os.getuid(),pid=os.getpid(),ppid=os.getppid()))
                try:result=execute(day,slot)
                except Exception as error:result=dict(status='ANALYSIS_FAILED',error_type=type(error).__name__)
                body=result.get('body') or failure(day,slot,result['status'])
                prediction=polymarket_answer(body)
                # Polymarket reports are delivered at each normal window. The final
                # window also carries the day's saved answers and valuation.
                closed=exchange().session_close(day).to_pydatetime().astimezone(NY)
                final_slot=max(config['slots'])
                if slot!=final_slot:
                    body = with_official(body,voo_fundamentals(ROOT/'data/valuation-telegram.json',now.astimezone(NY).date()))
                if slot==final_slot:
                    from research.report_tail import attach, tail_lines
                    body = attach(body,tail_lines(ROOT,day,now))
                    body = with_valuation(body,valuation_lines(ROOT/'data/valuation-telegram.json',now))
                    if len(config['slots'])>1 and prediction and DETAIL_BREAK in body:
                        history=dict(db.execute('SELECT key,body FROM windows WHERE key LIKE ?',(day+':%',)))
                        answers=[f"{s} ET｜"+(polymarket_answer(history.get(day+':'+s)) or '本窗口暂无报告')
                                 for s in sorted(config['slots']) if s<slot]
                        body+='\nPolymarket 日内回顾\n'+'\n'.join([*answers,f'{slot} ET｜{prediction}'])
                # The morning debate is always sent at once: it is the day's call (2026-12-09).
                deliver=(bool(prediction) or slot==final_slot or result['status']!='ANALYZED'
                         or result.get('macro_pressure') is True or slot==config.get('morning_slot'))
                # The day's final report waits for the after-close market odds (release_held).
                delivery=('HELD' if deliver and slot==final_slot and config.get('hold_until_odds') else
                          'PENDING' if deliver else 'LOCAL_ONLY')
                db.execute("UPDATE windows SET status=?,body=?,delivery=? WHERE key=?",(result['status'],body,delivery,key));db.commit()
                event(db,'ANALYSIS_COMPLETE',key,{k:v for k,v in result.items() if k!='body'})
            sender=sender or (lambda text:send(ROOT/'config/telegram.json',text))
            # Analysis may take time. No delivery outside the current 5min window.
            actual=datetime.now(timezone.utc) if execute is execute_analysis else now
            if gate(actual,config)==slot:deliver_pending(db,actual,sender)
            return dict(status='PROCESSED' if claim else 'ALREADY_CLAIMED',key=key)
        finally:db.close()


def scheduled_tick(now,config,state,*,report=None,valuation=None):
    # The daily report owns its window, including after an early close. Optional
    # valuation maintenance must never consume or suppress this claim.
    report = report or tick
    if not config['enabled'] or not exchange().is_session(now.astimezone(NY).date().isoformat()):
        return dict(status='NON_REPORTING_DAY',network_requests=0)
    if gate(now,config) is not None:
        return report(now,config,state)
    if valuation is None:
        from valuation_refresh import tick as valuation_tick
        valuation = lambda: valuation_tick(ROOT,now)
    result = valuation()
    return result if result is not None else report(now,config,state)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['tick','diagnose','status','notify-setup'])
    args=parser.parse_args();verify_package()
    config=json.loads((ROOT/'config/service.json').read_text());now=datetime.now(timezone.utc)
    if os.getuid()!=501:raise ValueError('ordinary_uid501_required')
    if args.mode=='tick':
        result = scheduled_tick(now,config,ROOT/'state')
        try:
            held = release_held(now,config,ROOT/'state')
        except Exception as error:
            held = dict(status='RELEASE_FAILED',error_type=type(error).__name__)
        if held is not None:
            result['held']=held
        if config['enabled'] and exchange().is_session(now.astimezone(NY).date().isoformat()):
            from research.constituent_sizing import tick as sizing_tick
            try:
                sizing = sizing_tick(ROOT,now)
            except (OSError, ValueError, TypeError) as error:
                sizing = dict(status='UNAVAILABLE',reason=type(error).__name__)
            if sizing is not None:
                result['constituent_sizing']=sizing
            from research.moomoo_evidence import tick as moomoo_tick
            moomoo = moomoo_tick(ROOT,now)
            if moomoo is not None:
                result['moomoo']=moomoo
    elif args.mode=='diagnose':result=dict(status='DIAGNOSTIC',uid=os.getuid(),ppid=os.getppid(),gate=gate(now,config),timezone='America/New_York',first_day=config['start_day'],network_requests=0)
    elif args.mode=='notify-setup':
        db=connect(ROOT/'state');key='installation:'+config['version']
        text='📊 ETF Duo｜报告程序与通道已配置\n系统调度待管理员安装授权。\n首日计划：2026-10-26\n交易日10:05／12:30／15:30 ET\nA、B独立封存后对照；每轮报告BUY／WAIT、证据缺口与模型依据。\n本条是安装通道验证，不是自然窗口分析结果。\n独立报告服务不读账户、不下单；原生产策略保持不变。'
        db.execute("INSERT OR IGNORE INTO windows(key,status,body,delivery) VALUES(?,'INSTALLATION',?,'PENDING')",(key,text));db.commit()
        # Only this dedicated installation row is eligible before market windows.
        rows=db.execute("SELECT delivery,message_id FROM windows WHERE key=?",(key,)).fetchone()
        if rows[0]=='PENDING':
            db.execute("UPDATE windows SET delivery='SENDING',attempts=attempts+1 WHERE key=?",(key,));db.commit()
            result=send(ROOT/'config/telegram.json',text)
            db.execute('UPDATE windows SET delivery=?,message_id=? WHERE key=?',(result['status'],result.get('message_id'),key));db.commit();event(db,'SETUP_TELEGRAM',key,result)
        else:result=dict(status=rows[0],message_id=rows[1])
        db.close()
    else:
        db=connect(ROOT/'state');result=dict(status='STATUS',windows=[dict(key=k,status=s,delivery=d,message_id=m) for k,s,d,m in db.execute('SELECT key,status,delivery,message_id FROM windows ORDER BY key')]);db.close()
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps(dict(status='ERROR',error_type=type(error).__name__)));raise SystemExit(1)
