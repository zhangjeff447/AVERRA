"""Bounded public-data GETs, immutable retrieval receipts, no broker fallback."""
import csv,io,json,math,os,statistics,time
from pathlib import Path
from datetime import datetime,timezone
from urllib.parse import urlparse,urlencode
from urllib.request import Request,urlopen
from common import atomic,sha,digest,utcnow,read

LIMITS={'fred':6,'finnhub':3,'yahoo':7,'invesco':2,'vaneck':2,'sia':1,'nasdaq':1,'alpaca':12}
HOSTS={'fred':{'fred.stlouisfed.org','api.stlouisfed.org'},'finnhub':{'finnhub.io'},'yahoo':{'query1.finance.yahoo.com','query2.finance.yahoo.com'},
       'invesco':{'dng-api.invesco.com'},'vaneck':{'www.vaneck.com'},'sia':{'www.semiconductors.org'},'nasdaq':{'api.nasdaq.com'},'alpaca':{'data.alpaca.markets'}}

class MarketOnly:
    def __init__(self,db,day):self.db=db;self.day=day
    def get(self,url,headers=None,*,timeout=15):
        if not 0<timeout<=15:raise ValueError('market_timeout_out_of_budget')
        host=urlparse(url).hostname
        provider=next((p for p,h in HOSTS.items() if host in h),None)
        if urlparse(url).scheme!='https' or provider is None:raise PermissionError('market_host_denied')
        if provider=='alpaca' and urlparse(url).path not in ('/v2/stocks/quotes/latest','/v2/stocks/trades/latest'):raise PermissionError('market_data_path_denied')
        count=self.db.execute('SELECT n FROM network WHERE day=? AND provider=?',(self.day,provider)).fetchone()
        n=count[0] if count else 0
        total=self.db.execute('SELECT COALESCE(sum(n),0) FROM network WHERE day=?',(self.day,)).fetchone()[0]
        if n>=LIMITS[provider] or total>=32:raise RuntimeError('provider_or_total_daily_budget_exhausted')
        self.db.execute('INSERT INTO network VALUES(?,?,1) ON CONFLICT(day,provider) DO UPDATE SET n=n+1',(self.day,provider));self.db.commit()
        # Redirects are denied rather than allowed to escape the host whitelist.
        from urllib.request import build_opener,HTTPRedirectHandler
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):raise PermissionError('market_redirect_denied')
        self.last_response={}
        started=time.monotonic()
        request=Request(url,headers=dict({'User-Agent':'ETF-ReadOnly-Shadow/3 contact local operator'},**(headers or {})),method='GET')
        import common
        common.NETWORK_ALLOWED=True
        try:
            with build_opener(NoRedirect()).open(request,timeout=timeout) as response:
                self.last_response=dict(http_status=response.status,rate_limit=response.headers.get('X-Ratelimit-Limit'),rate_remaining=response.headers.get('X-Ratelimit-Remaining'),rate_reset=response.headers.get('X-Ratelimit-Reset'))
                payload=response.read(4_000_001)
                if len(payload)>4_000_000:raise ValueError('response_too_large')
                return payload.decode()
        finally:
            self.last_response['roundtrip_seconds']=round(time.monotonic()-started,6)
            common.NETWORK_ALLOWED=False

def b_input(state,day,network):
    from b_data import collect
    import copy
    from quality import admission
    result=copy.deepcopy(collect(state,day,network))
    result['input'],result['admission_rejections']=admission(result['input'],Path(state)/'B/raw')
    return result

def analyze_role(role,data,state):
    import subprocess,sys,sqlite3
    from etf.dual.store import locked
    state=Path(state)
    env={k:v for k,v in os.environ.items() if k in ('PATH','LANG')}
    env.update(PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1')
    out=subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('worker.py')),role,str(state/role/'memory.sqlite')],input=json.dumps(data,allow_nan=False),capture_output=True,text=True,check=True,timeout=30,env=env,cwd=Path(__file__).resolve().parents[1]/'frozen')
    result=json.loads(out.stdout)
    # Verify the worker's append-only memory before acknowledging completion.
    with sqlite3.connect(state/role/'memory.sqlite') as db:
        row=db.execute('SELECT input_hash,payload,output_hash FROM results WHERE key=?',(data['date'],)).fetchone()
    expected=digest(dict(data=data,code_hash=result['analysis_code_hash']))
    if not row or row[0]!=expected or digest(json.loads(row[1]))!=row[2] or row[2]!=digest(result):raise ValueError('worker_lock_verification_failed')
    locked(state/role/'completion-receipts.sqlite',data['date'],dict(input_hash=expected,output_hash=row[2]),
           lambda:dict(role=role,date=data['date'],input_hash=expected,output_hash=row[2],verified_locked_at=utcnow()))
    return result

