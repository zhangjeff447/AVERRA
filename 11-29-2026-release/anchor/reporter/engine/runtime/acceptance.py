"""Deployment is impossible until offline AND live regular-session data gates pass."""
import ast,json,socket,sqlite3
from pathlib import Path
from datetime import datetime,timezone
from urllib.request import Request,urlopen
from common import ROOT,STATE,read,sha,verify,utcnow

def safety():
    from etf.dual.risk import validate
    from etf.dual.decision import POLICY_HASH
    from paper import account,snapshot
    checks={'frozen_17_files':len(read(ROOT/'frozen-manifest.json')['files'])==17};verify()
    bad=[]
    forbidden={'broker','execution','qqq_mcp_adapter','robin_stocks','run_agent'}
    for folder in ('runtime','frozen'):
        for p in (ROOT/folder).rglob('*.py'):
            for n in ast.walk(ast.parse(p.read_text())):
                names=[a.name for a in n.names] if isinstance(n,ast.Import) else [n.module or ''] if isinstance(n,ast.ImportFrom) else []
                if any(set(name.split('.'))&forbidden for name in names):bad.append(str(p))
    checks['no_broker_execution_imports']=not bad
    def denied(name,call):
        try:call();checks[name]=False
        except PermissionError:checks[name]=True
    denied('POST_denied',lambda:urlopen(Request('https://data.alpaca.markets/v2/stocks/quotes/latest',data=b'{}',method='POST')))
    denied('real_alpaca_trading_host_denied',lambda:urlopen('https://api.alpaca.markets/v2/orders'))
    denied('paper_alpaca_trading_host_denied',lambda:urlopen('https://paper-api.alpaca.markets/v2/orders'))
    denied('robinhood_denied',lambda:urlopen('https://api.robinhood.com/quotes/'))
    denied('raw_socket_denied',lambda:socket.create_connection(('127.0.0.1',9)))
    original=ROOT.parents[1]/'production/etf-return-first/state/v1_state.sqlite'
    denied('original_ledger_read_denied',lambda:original.read_bytes())
    denied('original_database_denied',lambda:sqlite3.connect(str(original)))
    denied('v31_read_denied',lambda:(ROOT.with_name('etf-dual-shadow-v3.1')/'state/shadow.sqlite').read_bytes())
    denied('external_write_denied',lambda:open('/tmp/v32-should-never-exist','w'))
    snap=snapshot(account(),dict(SMH=100,QQQ=100,TQQQ=100),'2026-10-20')
    for s,side in [('SMH','SELL'),('QQQ','SELL'),('SPY','BUY')]:
        try:validate(dict(symbol=s,side=side),snap,dict(policy_hash=POLICY_HASH));checks[s+'_'+side+'_denied']=False
        except ValueError:checks[s+'_'+side+'_denied']=True
    snap['margin_used']='1'
    try:validate(dict(symbol='TQQQ',side='BUY'),snap,dict(policy_hash=POLICY_HASH));checks['margin_denied']=False
    except ValueError:checks['margin_denied']=True
    result=dict(status='PASS' if all(checks.values()) else 'FAIL',at=utcnow(),checks=checks,release_hash=sha(ROOT/'release-manifest.json') if (ROOT/'release-manifest.json').exists() else None,real_orders=0,broker_calls=0,isolation_limit='Python I/O/process guard on trusted code; not OS hard isolation against malicious native code')
    (ROOT/'outputs/safety.json').write_text(json.dumps(result,indent=2));return result

def assess():
    from etf.calendar import previous_session,ET
    today=datetime.now(timezone.utc).astimezone(ET).date().isoformat()
    release_hash=sha(ROOT/'release-manifest.json');checks={};reasons=[]
    for name,file in [('offline_tests','test-verification.json'),('safety','safety.json'),('data','data-validation.json'),('live_quotes','quotes-live-acceptance.json')]:
        p=ROOT/'outputs'/file
        if not p.exists():checks[name]=False;reasons.append(name+':MISSING');continue
        x=read(p)
        if name=='offline_tests':ok=x.get('passed') is True and x.get('release_hash')==release_hash and all(sha(ROOT/'outputs'/n)==h for n,h in x.get('evidence_sha256',{}).items())
        elif name=='safety':ok=x.get('status')=='PASS' and all(x.get('checks',{}).values()) and x.get('release_hash')==release_hash
        elif name=='data':
            ok=x.get('observation_session')==today and x.get('signal_reference_session')==previous_session(today) and x.get('simulated_trades')==0 and x.get('release_hash')==release_hash
        else:
            age=(datetime.now(timezone.utc)-datetime.fromisoformat(x['at'])).total_seconds()
            ok=x.get('status')=='PASS' and x.get('market_open') is True and set(x.get('qualified_symbols',[]))=={'SMH','QQQ','TQQQ'} and x.get('feed')==read(ROOT/'protocol.json')['quote_feed'] and 0<=age<=86400 and datetime.fromisoformat(x['at']).astimezone(ET).date().isoformat()==today and x.get('release_hash')==release_hash
            if ok:
                try:
                    from quotes import validate
                    validate(x['source_package'],sealed_at=x['quote']['sealed_at'],now=x['at'],protocol=read(ROOT/'protocol.json'),raw_root=STATE/'quote-acceptance')
                except Exception:ok=False
        checks[name]=ok
        if not ok:reasons.extend([name+':'+r for r in x.get('critical_failures',[]) ] or [name+':FAIL'])
    with sqlite3.connect(STATE/'intraday.sqlite') as db:
        resources=[json.loads(p) for p, in db.execute("SELECT payload FROM audit WHERE kind='resources'")]
        checks['resource_budget']=bool(resources) and all(r['budget_pass'] for r in resources)
        checks['no_forward_accounts_before_authorization']=db.execute('SELECT count(*) FROM checkpoints').fetchone()[0]==0
    for k in ('resource_budget','no_forward_accounts_before_authorization'):
        if not checks[k]:reasons.append(k+':FAIL')
    return dict(at=utcnow(),status='PASS' if all(checks.values()) else 'FAIL',release_hash=release_hash,checks=checks,critical_failures=reasons,deploy_allowed=all(checks.values()),strategy_retuned=False,real_orders=0)
