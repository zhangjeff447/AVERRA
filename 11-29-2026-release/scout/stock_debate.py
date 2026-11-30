"""Independent post-close A/B debate with public C and sealed KiT D witnesses."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as clock_time, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from stock_debate_data import CLAIMS, ET, digest, readonly, saved_inputs, seal
from stock_debate_model import CodexResearch
from stock_debate_witnesses import collect_c, collect_d
from stock_debate_display import render

ROOT = Path(__file__).resolve().parent
STANCES = ('SUPPORTED', 'REFUTED', 'UNRESOLVED')


def response_schema(judge=False):
    finding = dict(type='object', additionalProperties=False,
        properties=dict(claim=dict(type='string',enum=list(CLAIMS)),
            stance=dict(type='string',enum=list(STANCES)),
            evidence_ids=dict(type='array',items=dict(type='string'),maxItems=5),
            reason=dict(type='string',maxLength=90)),
        required=['claim','stance','evidence_ids','reason'])
    properties = dict(claims=dict(type='array',items=finding,minItems=4,maxItems=4),
                      summary=dict(type='string',maxLength=150))
    if judge:
        finding['properties']['plain_reason'] = dict(type='string',minLength=1,maxLength=30)
        finding['required'].append('plain_reason')
        properties['plain_headline'] = dict(type='string',minLength=1,maxLength=20)
    if not judge:
        properties['requests'] = dict(type='array',maxItems=2,items=dict(type='object',
            additionalProperties=False, properties=dict(source_id=dict(type='string',enum=['AGENT_C','AGENT_D']),
            question=dict(type='string',maxLength=140)),required=['source_id','question']))
    return dict(type='object', additionalProperties=False, properties=properties, required=list(properties))


def validate(value, evidence, judge=False):
    required = {'claims','summary'} | ({'plain_headline'} if judge else {'requests'})
    if not isinstance(value,dict) or set(value) != required or not isinstance(value['summary'],str) or len(value['summary'])>150:
        raise ValueError('MODEL_SCHEMA_INVALID')
    if judge and (not isinstance(value['plain_headline'],str) or not value['plain_headline'].strip()
                  or len(value['plain_headline'])>20 or '\n' in value['plain_headline']):
        raise ValueError('MODEL_HEADLINE_INVALID')
    rows = value['claims']
    if not isinstance(rows,list) or len(rows)!=4 or {r.get('claim') for r in rows} != set(CLAIMS):
        raise ValueError('MODEL_CLAIMS_INVALID')
    for row in rows:
        fields = {'claim','stance','evidence_ids','reason'} | ({'plain_reason'} if judge else set())
        if set(row) != fields or row['stance'] not in STANCES:
            raise ValueError('MODEL_CLAIM_SCHEMA_INVALID')
        ids = row['evidence_ids']
        if not isinstance(ids,list) or len(ids)>5 or any(not isinstance(k,str) or k not in evidence for k in ids):
            raise ValueError('UNKNOWN_EVIDENCE_ID')
        if not isinstance(row['reason'],str) or len(row['reason'])>90:
            raise ValueError('MODEL_REASON_INVALID')
        if judge and (not isinstance(row['plain_reason'],str) or not row['plain_reason'].strip()
                      or len(row['plain_reason'])>30 or '\n' in row['plain_reason']):
            raise ValueError('MODEL_PLAIN_REASON_INVALID')
        if row['stance'] != 'UNRESOLVED' and not ids:
            row.update(stance='UNRESOLVED',reason='缺少可引用证据')
            if judge:
                row['plain_reason']='缺少可引用证据'
                value['plain_headline']='关键信息仍待确认'
    if not judge:
        requests = value['requests']
        if not isinstance(requests,list) or len(requests)>2:
            raise ValueError('MODEL_REQUESTS_INVALID')
        for request in requests:
            if set(request)!= {'source_id','question'} or request['source_id'] not in ('AGENT_C','AGENT_D') or not isinstance(request['question'],str) or len(request['question'])>140:
                raise ValueError('MODEL_REQUEST_INVALID')
    return value


def enforce_judge(value, evidence):
    value = validate(value,evidence,True)
    for row in value['claims']:
        roles = {evidence[key]['role'] for key in row['evidence_ids']}
        if roles == {'C'}:
            row.update(stance='UNRESOLVED',reason='预测市场价格不足以单独支持该结论',plain_reason='仅有预测市场价格，证据不足')
            value['plain_headline']='关键信息仍待确认'
        if row['claim']=='DRAWDOWN_RISK_ELEVATED' and roles <= {'C','D'}:
            row.update(stance='UNRESOLVED',reason='风险模型仍需独立证据复核',plain_reason='风险模型仍需独立证据复核')
            value['plain_headline']='关键信息仍待确认'
    return value


def debate_stock(item, c, d, model, deadline):
    ticker = item['ticker']
    rows = [*item['evidence'], *c['evidence']]
    if d:
        rows.append(d)
    evidence = {r['id']:r for r in rows}
    from market_regime import market_session
    cursor = date.fromisoformat(item['day'])
    event_dates = []
    while len(event_dates)<10:
        cursor += timedelta(days=1)
        if market_session(cursor):
            event_dates.append(cursor.isoformat())
    initial = {}
    for role in ('A','B'):
        visible = {k:r for k,r in evidence.items() if r['role'] in (role,'C','D')}
        context = dict(ticker=ticker,day=item['day'],claim_ids=CLAIMS,event_window_dates=event_dates,evidence=list(visible.values()),
            witnesses=dict(AGENT_C=c['status'], AGENT_D='AVAILABLE' if d else 'UNAVAILABLE'))
        initial[role] = validate(model(role,'initial',context,response_schema(),deadline),visible)
    requests = {key:[] for key in ('AGENT_C','AGENT_D')}
    for result in initial.values():
        for request in result['requests']:
            requests[request['source_id']].append(request['question'])
    answers = []
    for source, questions in requests.items():
        if questions:
            role = source[-1]
            answer = dict(id='answer:'+role+':'+ticker,role=role,as_of=item['day'],
                facts=dict(questions=list(dict.fromkeys(questions)),
                    status=c['status'] if role=='C' else ('AVAILABLE' if d else 'UNAVAILABLE'),
                    sealed_evidence=[r for r in rows if r['role']==role]))
            answers.append(answer)
            evidence[answer['id']] = answer
    final = initial
    if answers:
        final = {}
        for role in ('A','B'):
            context = dict(ticker=ticker,day=item['day'],claim_ids=CLAIMS,event_window_dates=event_dates,evidence=list(evidence.values()),
                           own=initial[role],sealed_peer=initial['B' if role=='A' else 'A'],answers=answers)
            final[role] = validate(model(role,'revise',context,response_schema(),deadline),evidence)
            if final[role]['requests']:
                raise ValueError('SECOND_WITNESS_ROUND_NOT_ALLOWED')
    context = dict(ticker=ticker,day=item['day'],claim_ids=CLAIMS,event_window_dates=event_dates,evidence=list(evidence.values()),
                   initial=initial,final=final,witness_answers=answers)
    judgment = enforce_judge(model('JUDGE','adjudicate',context,response_schema(True),deadline),evidence)
    for row in judgment['claims']:
        if row['claim']=='EVENT_RISK_NEAR' and row['stance']=='SUPPORTED':
            dated = any(event.get('date') in event_dates for key in row['evidence_ids']
                if evidence[key]['role']=='B' for event in evidence[key]['facts'].get('events',[]))
            if not dated:
                row.update(stance='UNRESOLVED',reason='缺少未来十个交易日内的官方事件日期',plain_reason='未来两周没有核实到明确日期')
                judgment['plain_headline']='关键信息仍待确认'
    return dict(ticker=ticker,status='COMPLETE',initial=initial,final=final,judgment=judgment,
                c_status=c['status'],d_view=d['facts']['view'] if d else 'UNAVAILABLE',
                evidence=rows,witness_answers=answers)


def initialize(path):
    db = sqlite3.connect(path, timeout=5)
    db.executescript('''
        CREATE TABLE IF NOT EXISTS debate_runs(day TEXT PRIMARY KEY,started_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS debate_results(day TEXT,ticker TEXT,payload TEXT,sha256 TEXT,PRIMARY KEY(day,ticker));
        CREATE TABLE IF NOT EXISTS debate_verdicts(trading_date TEXT,ticker TEXT,claim TEXT,
            a TEXT,b TEXT,c_status TEXT,d_view TEXT,verdict TEXT,reason TEXT,evidence_ids TEXT,
            receipts TEXT,sha256 TEXT,PRIMARY KEY(trading_date,ticker,claim));
        CREATE TABLE IF NOT EXISTS debate_delivery(day TEXT PRIMARY KEY,claimed_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS debate_delivery_receipts(day TEXT PRIMARY KEY,payload TEXT NOT NULL,sha256 TEXT NOT NULL);
    ''')
    for table in ('debate_runs','debate_results','debate_verdicts','debate_delivery','debate_delivery_receipts'):
        for operation in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'debate_record_immutable'); END")
    db.commit()
    return db


def record_result(db, day, result, receipts):
    payload = dict(result,day=day,receipts=receipts,recorded_at=datetime.now(timezone.utc).isoformat())
    checksum = digest(payload)
    with db:
        db.execute('INSERT INTO debate_results VALUES(?,?,?,?)',(day,result['ticker'],json.dumps(payload,ensure_ascii=False),checksum))
        if result['status']=='COMPLETE':
            opinions = {role:{c['claim']:c['stance'] for c in result['final'][role]['claims']} for role in ('A','B')}
            for row in result['judgment']['claims']:
                db.execute('INSERT INTO debate_verdicts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (day,result['ticker'],row['claim'],opinions['A'][row['claim']],opinions['B'][row['claim']],
                     result['c_status'],result['d_view'],row['stance'],row['reason'],
                     json.dumps(row['evidence_ids']),json.dumps(receipts),checksum))


def send(db, day, body, root):
    from stock_agent import load_env, request_json
    load_env(Path(root)/'.env')
    token = os.environ.get('STOCK_TELEGRAM_BOT_TOKEN') or os.environ.get('STOCK_TELEGRAM_TOKEN')
    chat = os.environ.get('STOCK_TELEGRAM_CHAT_ID')
    if not token or not chat:
        raise ValueError('STOCK_BOT_CREDENTIALS_MISSING')
    with db:
        db.execute('INSERT INTO debate_delivery VALUES(?,?)',(day,datetime.now(timezone.utc).isoformat()))
    try:
        response = request_json(f'https://api.telegram.org/bot{token}/sendMessage',
            {'chat_id':chat,'text':body,'parse_mode':'HTML'},retry=False)
        mid = response.get('result',{}).get('message_id') if response.get('ok') else None
        if type(mid) is not int or mid<=0:
            raise ValueError('DEBATE_TELEGRAM_UNCONFIRMED')
        payload = dict(status='SENT',message_id=mid)
    except Exception as exc:
        payload = dict(status='UNKNOWN',reason=type(exc).__name__)
    with db:
        db.execute('INSERT INTO debate_delivery_receipts VALUES(?,?,?)',(day,json.dumps(payload),digest(payload)))
    return payload


def tick(root=ROOT, now=None, *, model_factory=CodexResearch, c_collector=collect_c,
         d_collector=collect_d, sender=send):
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(ET)
    # Reserve eight minutes, ending before 17:15, including witness/model collection and delivery.
    if not clock_time(16,0)<=local.time()<clock_time(17,7):
        return dict(status='OUTSIDE_DEBATE_WINDOW')
    import hashlib
    manifest = json.loads((root/'stock_debate_manifest.json').read_text())
    for name, expected in manifest['files'].items():
        if hashlib.sha256((root/name).read_bytes()).hexdigest()!=expected:
            return dict(status='DEBATE_IMPLEMENTATION_HASH_CHANGED',file=name)
    day = local.date().isoformat()
    with readonly(root/'data/shadow_daily_state.db') as state:
        run = state.execute('SELECT * FROM shadow_daily_runs WHERE trading_date=?',(day,)).fetchone()
    if not run or run['state']!='COMPLETE' or run['telegram_status']!='SENT':
        return dict(status='DAILY_SUMMARY_NOT_SENT')
    folder = root/'data/stock_debate'/day
    folder.mkdir(parents=True,exist_ok=True)
    with initialize(root/'data/stock_debate.sqlite') as db:
        try:
            with db:
                db.execute('INSERT INTO debate_runs VALUES(?,?)',(day,now.isoformat()))
        except sqlite3.IntegrityError:
            return dict(status='DEBATE_ALREADY_CLAIMED',day=day)
        delivery_deadline = min(time.time()+480,datetime.combine(local.date(),clock_time(17,15),ET).timestamp())
        deadline = delivery_deadline-35
        results, errors = [], []
        receipts = []
        try:
            inputs = saved_inputs(root,day)
            # Authenticate before any model invocation or witness generation.
            model = model_factory(folder/'model',max_calls=25,call_seconds=45,judge_seconds=70)
            with readonly(root/'data/market_data.db') as market:
                names = {r['ticker']:(market.execute('SELECT company_name FROM securities WHERE ticker=?',(r['ticker'],)).fetchone() or [r['ticker']])[0] or r['ticker'] for r in inputs}
            with ThreadPoolExecutor(max_workers=2) as pool:
                cf = pool.submit(c_collector,names,min(deadline,time.time()+40))
                df = pool.submit(d_collector,root.parent,day,list(names),min(deadline,time.time()+185))
                try:
                    c = cf.result()
                except Exception as exc:
                    c = {ticker:dict(status='UNAVAILABLE',evidence=[],reasons=[type(exc).__name__+':'+str(exc)[:90]]) for ticker in names}
                try:
                    d,d_error = df.result()
                except Exception as exc:
                    d,d_error = {}, 'KIT_UNAVAILABLE:'+type(exc).__name__+':'+str(exc)[:90]
            if d_error:
                errors.append(d_error)
            c_reasons = sorted({reason for row in c.values() for reason in row.get('reasons',[])})
            if c_reasons:
                errors.append('预测市场复核受限 · '+' / '.join(c_reasons[:2]))
            seal(folder/'witnesses.json',dict(c=c,d=d,d_error=d_error))
            with ThreadPoolExecutor(max_workers=5) as pool:
                futures = [(item,pool.submit(debate_stock,item,c[item['ticker']],d.get(item['ticker']),model,deadline)) for item in inputs]
                for item,future in futures:
                    try:
                        result = future.result()
                    except Exception as exc:
                        result = dict(ticker=item['ticker'],status='INCOMPLETE',reason=type(exc).__name__+':'+str(exc)[:100])
                    results.append(result)
            receipts = model.receipts
        except Exception as exc:
            errors.append(type(exc).__name__+':'+str(exc)[:140])
        for result in results:
            record_result(db,day,result,[r for r in receipts if r.get('ticker')==result['ticker']])
        seal(folder/'result.json',dict(day=day,results=results,errors=errors,receipts=receipts,
            automatic_trading=False,screening_changed=False,model_calls=len(receipts)))
        for error in errors:
            logging.warning("Stock debate diagnostic: %s",error)
        for result in results:
            if result["status"]!="COMPLETE":
                logging.warning("Stock debate diagnostic for %s: %s",result["ticker"],result["reason"])
        body = render(day,results,errors)
        if time.time() >= delivery_deadline-30:
            return dict(status='DEBATE_DELIVERY_DEADLINE',day=day)
        delivery=sender(db,day,body,root)
        return dict(status='DEBATE_FINISHED',day=day,stocks=len(results),model_calls=len(receipts),errors=errors,delivery=delivery)


def launch_after_summary(root, result, now=None):
    """A separate child process; failures cannot change the close-run result."""
    now = now or datetime.now(timezone.utc)
    if result.get('status') not in ('COMPLETE','ALREADY_COMPLETE') or not clock_time(16,0)<=now.astimezone(ET).time()<clock_time(17,7):
        return
    try:
        with (Path(root)/'data/stock_debate.log').open('a') as log:
            subprocess.Popen([sys.executable,'-B',str(Path(root)/'stock_debate.py')],
                stdout=log,stderr=log,cwd=root,start_new_session=True,
                env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
    except OSError as exc:
        # The daily scheduler has already committed and delivered its summary.
        print(json.dumps(dict(debate_status='LAUNCH_FAILED',reason=type(exc).__name__)))


if __name__=='__main__':
    print(json.dumps(tick(),ensure_ascii=False))
