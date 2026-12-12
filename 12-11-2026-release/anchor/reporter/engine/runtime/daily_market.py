"""Own raw history receipts; current partial daily bar never enters A."""
import json,math
from pathlib import Path
from datetime import datetime
from common import atomic,read,sha,utcnow

def obtain(state,day,network,*,closing=False):
    from etf.calendar import exchange,previous_session,ET
    root=Path(state)/'daily-market'/(day+('-close' if closing else '-prior'))
    receipt=root/'package.json'
    if receipt.exists():return read(receipt)
    root.mkdir(parents=True,exist_ok=True,mode=0o700);bars={};meta={};actions={};adjusted={}
    expected=day if closing else previous_session(day)
    for s in ('SMH','QQQ','TQQQ'):
        url='https://query1.finance.yahoo.com/v8/finance/chart/'+s+'?range=2y&interval=1d&events=div%2Csplits&includeAdjustedClose=true'
        at=utcnow();raw=network.get(url);got=utcnow();p=root/(s+'.raw');p.write_text(raw);p.chmod(0o600)
        c=json.loads(raw)['chart']['result'][0]
        if c['meta']['symbol']!=s or c['meta'].get('currency')!='USD':raise ValueError('daily_market_identity')
        quotes=c['indicators']['quote'][0];adj=c['indicators']['adjclose'][0]['adjclose'];events=c.get('events',{})
        dividends={datetime.fromtimestamp(x['date'],ET).date().isoformat():float(x['amount']) for x in events.get('dividends',{}).values()}
        splits={datetime.fromtimestamp(x['date'],ET).date().isoformat():float(x['numerator'])/float(x['denominator']) for x in events.get('splits',{}).values()}
        ds=[];ap=[];full=[]
        for i,t in enumerate(c['timestamp']):
            d=datetime.fromtimestamp(t,ET).date().isoformat()
            if d>expected:continue
            values={k:quotes[v][i] for k,v in [('open','open'),('high','high'),('low','low'),('close','close')]}
            if any(isinstance(v,bool) or v is None or not math.isfinite(float(v)) or v<=0 for v in values.values()):raise ValueError('daily_bad_OHLC')
            if not values['low']<=min(values['open'],values['close'])<=max(values['open'],values['close'])<=values['high']:raise ValueError('daily_OHLC_order')
            if adj[i] is None or not math.isfinite(float(adj[i])) or adj[i]<=0:raise ValueError('daily_adjusted_invalid')
            ds.append(d);ap.append(float(adj[i]));full.append(dict(date=d,**values,dividend=dividends.get(d,0.),split=splits.get(d,0.)))
        if len(ds)<300 or ds!=sorted(set(ds)) or ds[-1]!=expected or ds!=[x.strftime('%Y-%m-%d') for x in exchange().sessions_in_range(ds[0],expected)]:raise ValueError('completed_daily_history_missing_or_stale')
        if closing and c['meta'].get('regularMarketTime',0)<exchange().session_close(day).timestamp()-120:raise ValueError('daily_close_not_final')
        bars[s]=full;adjusted[s]=ap;actions[s]=dict(dividend=dividends.get(day,0.),split=splits.get(day,0.))
        meta[s]=dict(url=url,request_started_at=at,received_at=got,raw_path=str(p),raw_sha256=sha(p))
    result=dict(completed_session=expected,bars=bars,source_receipts=meta,session_actions=actions,
                current_signal=dict(date=expected,sma50=str(sum(adjusted['QQQ'][-50:])/50),sma200=str(sum(adjusted['QQQ'][-200:])/200)))
    atomic(receipt,result);return result
