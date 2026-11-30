"""B-only Finnhub (OpenStock route) and FRED. No broker/Yahoo fallback or LLM."""
import csv,io,json,os,hashlib,math,statistics
from pathlib import Path
from datetime import datetime,timezone
from urllib.request import Request,urlopen
from urllib.parse import urlencode
from .decision import POLICY
from .store import locked


def get(url,headers=None):
    # Never log URLs: provider keys are sent only via a header.
    with urlopen(Request(url,headers=headers or {}),timeout=15) as response:return response.read().decode()


def collect(state,day,*,now=None):
    now=now or datetime.now(timezone.utc);root=Path(state)
    def fetch():
        out=dict(date=day,cutoff=now.isoformat(),platform=POLICY['b_platform'],reference_commit=POLICY['b_reference_commit'],valuations={},macro={})
        health=[];key=os.environ.get('ETF_B_FINNHUB_API_KEY')
        # OpenStock's placeholder PE is never consumed. Fetch independent holdings
        # only; full constituent fundamentals require explicit licensed bulk input.
        for symbol in ('SMH','QQQ'):
            raw={}
            if key:
                try:raw=json.loads(get('https://finnhub.io/api/v1/etf/holdings?'+urlencode(dict(symbol=symbol)),{'X-Finnhub-Token':key}))
                except Exception:health.append(symbol+':FINNHUB_UNAVAILABLE')
            else:health.append(symbol+':FINNHUB_KEY_MISSING')
            out['valuations'][symbol]={}
            # Raw responses are retained in B memory only for provenance, not scores.
            (root/'raw').mkdir(parents=True,exist_ok=True,mode=0o700)
            p=root/'raw'/(day+'-'+symbol+'.json');p.write_text(json.dumps(raw));p.chmod(0o600)
        if key:
            # B's own market-risk feed. Never reuse A's prices or conclusions.
            try:
                from datetime import timedelta
                end=int(now.timestamp());start=int((now-timedelta(days=70)).timestamp())
                url='https://finnhub.io/api/v1/stock/candle?'+urlencode(dict(symbol='QQQ',resolution='D',**{'from':start,'to':end}))
                raw_text=get(url,{'X-Finnhub-Token':key});candles=json.loads(raw_text)
                if len(candles.get('t',[]))!=len(candles.get('c',[])):raise ValueError('candle_length_mismatch')
                rows=[(datetime.fromtimestamp(t,timezone.utc).date().isoformat(),float(c)) for t,c in zip(candles.get('t',[]),candles.get('c',[]))]
                rows=[(d,c) for d,c in rows if d<day and math.isfinite(c) and c>0]
                if candles.get('s')!='ok' or len(rows)<21 or [d for d,c in rows]!=sorted(set(d for d,c in rows)):raise ValueError('independent_history_insufficient')
                prices=[c for d,c in rows[-21:]];vol=statistics.stdev(math.log(b/a) for a,b in zip(prices[:-1],prices[1:]))*math.sqrt(252)
                raw_path=root/'raw'/(day+'-B-QQQ-candles.json');raw_path.write_text(raw_text);raw_path.chmod(0o600)
                out['leverage']=dict(qqq_volatility=dict(value=vol,as_of=rows[-1][0],available_at=now.isoformat(),provider='finnhub',source_url='https://finnhub.io/docs/api/stock-candles',scope='index_underlying',underlying='QQQ',methodology='B-only20 completed-session log-return annualized volatility',raw_sha256=hashlib.sha256(raw_text.encode()).hexdigest()))
            except Exception:health.append('B_QQQ_RISK_FEED_UNAVAILABLE')
        for name,series in [('fed_funds','DFF'),('dgs10','DGS10'),('dgs2','DGS2'),('t10y2y','T10Y2Y'),('nfci','NFCI'),('inflation_yoy','CPIAUCSL')]:
            try:
                url='https://fred.stlouisfed.org/graph/fredgraph.csv?'+urlencode(dict(id=series,cosd=str(int(day[:4])-2)+'-01-01',coed=day))
                payload=get(url);raw_path=root/'raw'/(day+'-'+series+'.csv');raw_path.write_text(payload);raw_path.chmod(0o600)
                raw_hash=hashlib.sha256(payload.encode()).hexdigest()
                rows=list(csv.DictReader(io.StringIO(payload)));rows=[r for r in rows if r[series] not in ('','.','nan')]
                row=rows[-1];asof=next(v for k,v in row.items() if k!=series)
                value=float(row[series])
                if name=='inflation_yoy':
                    if len(rows)<13:raise ValueError('inflation_history_insufficient')
                    value=(value/float(rows[-13][series])-1)*100
                out['macro'][name]=dict(value=value,as_of=asof,available_at=now.isoformat(),provider='fred',
                    raw_sha256=raw_hash,retrieved_at=now.isoformat(),source_url='https://fred.stlouisfed.org/series/'+series,methodology='FRED current vintage; usable only after retrieval, never backdated')
            except Exception:health.append(series+':FRED_UNAVAILABLE')
        return dict(input=out,health=health)
    return locked(root/'source-cache.sqlite',day+':schema2',dict(day=day,schema=2),fetch)


def vintage(series,vintage_day,state,*,decision_cutoff):
    """Explicit one-vintage ALFRED request, never an unbounded historical crawl.

    Daily vintage availability is conservatively assigned end-of-day St Louis;
    same-day intraday availability is not inferred from an observation date.
    """
    from datetime import date,time
    from zoneinfo import ZoneInfo
    key=os.environ.get('ETF_B_FRED_API_KEY')
    if not key:return dict(status='NEEDS_FRED_API_KEY',records=[])
    cutoff=datetime.fromisoformat(decision_cutoff)
    if cutoff.tzinfo is None:raise ValueError('vintage_cutoff_timezone_missing')
    def fetch():
        params=dict(series_id=series,api_key=key,file_type='json',realtime_start=vintage_day,realtime_end=vintage_day)
        try:raw=json.loads(get('https://api.stlouisfed.org/fred/series/observations?'+urlencode(params)))
        except Exception:return dict(status='VINTAGE_UNAVAILABLE',records=[])
        records=[]
        for row in raw.get('observations',[]):
            if row.get('value') in (None,'.',''):continue
            start=row.get('realtime_start');end=row.get('realtime_end')
            if not start or not end or not start<=vintage_day<=end:continue
            available=datetime.combine(date.fromisoformat(vintage_day),time(23,59,59),tzinfo=ZoneInfo('America/Chicago')).astimezone(timezone.utc)
            if available>cutoff:continue
            records.append(dict(value=float(row['value']),as_of=row['date'],available_at=available.isoformat(),vintage_at=available.isoformat(),provider='alfred',source_url='https://fred.stlouisfed.org/series/'+series,methodology='ALFRED selected real-time vintage; conservative day-end availability',intraday_release_verified=False))
        return dict(status='AVAILABLE' if records else 'NO_RECORD_BEFORE_CUTOFF',records=records)
    return locked(Path(state)/'vintages.sqlite',series+':'+vintage_day+':'+decision_cutoff,dict(series=series,vintage_day=vintage_day,cutoff=decision_cutoff),fetch)
