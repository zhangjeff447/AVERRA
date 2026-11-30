"""Point-in-time ETF look-through aggregation; no analyst or account imports."""
from datetime import datetime,date
import math


def aggregate(snapshot,underlying,cutoff):
    if not isinstance(snapshot,dict) or snapshot.get('underlying')!=underlying:return {}
    try:
        available=datetime.fromisoformat(snapshot['available_at']);asof=date.fromisoformat(snapshot['as_of'])
        if available.tzinfo is None or available>cutoff or asof>cutoff.date() or (cutoff.date()-asof).days>100:return {}
        if snapshot['provider'] not in ('finnhub','invesco','vaneck','nasdaq') or not snapshot.get('source_url'):return {}
    except (KeyError,TypeError,ValueError):return {}
    holdings=snapshot.get('holdings',[]);symbols=[h.get('symbol') for h in holdings]
    if not holdings or len(set(symbols))!=len(symbols) or None in symbols:return {}
    weights=[h.get('weight') for h in holdings]
    if any(isinstance(w,bool) or not isinstance(w,(int,float)) or not math.isfinite(w) or w<0 for w in weights):return {}
    if not .95<=sum(weights)<=1.001:return {}
    def value(h,key):
        item=h.get('metrics',{}).get(key)
        if not isinstance(item,dict):return None
        try:
            t=datetime.fromisoformat(item['available_at']);d=date.fromisoformat(item['as_of']);v=item['value']
            if t.tzinfo is None or t>cutoff or d>cutoff.date() or (cutoff.date()-d).days>100:return None
            if item['provider'] not in ('finnhub','invesco','vaneck','nasdaq') or not item.get('source_url') or not item.get('methodology'):return None
            if isinstance(v,bool) or not math.isfinite(float(v)):return None
            return float(v)
        except (KeyError,TypeError,ValueError):return None
    result={};coverage={}
    for key in ('pe','forward_pe','ps','pb','fcf_yield','earnings_growth'):
        rows=[(h['weight'],value(h,key),h) for h in holdings]
        valid=[(w,v,h) for w,v,h in rows if v is not None and (key in ('fcf_yield','earnings_growth') or v>0)]
        coverage[key]=sum(w for w,_,_ in valid)
        # No unobserved holdings are silently normalized away.
        if coverage[key]<.95 or coverage[key]<sum(weights)-.001:continue
        if key in ('pe','forward_pe','ps','pb'):v=coverage[key]/sum(w/x for w,x,_ in valid)
        elif key=='fcf_yield':v=sum(w*x for w,x,_ in valid)/coverage[key]
        else:
            # Aggregate growth on current composition, weighted by earnings,
            # never by company count or current market-cap weights alone.
            pairs=[(w,value(h,'pe'),g) for w,g,h in valid]
            if any(pe is None or pe<=0 or g<=-1 for _,pe,g in pairs):continue
            current=sum(w/pe for w,pe,g in pairs);previous=sum(w/pe/(1+g) for w,pe,g in pairs)
            v=current/previous-1
        result[key]=dict(value=v,provider=snapshot['provider'],as_of=snapshot['as_of'],available_at=snapshot['available_at'],
            source_url=snapshot['source_url'],scope='fund_underlying',underlying=underlying,
            methodology='PIT current-composition weighted earnings growth' if key=='earnings_growth' else 'PIT weighted yield aggregation v1',coverage=coverage[key])
    # PEG is meaningful only with an explicitly supplied matching forward growth horizon.
    growth=snapshot.get('expected_growth')
    if growth and snapshot.get('growth_horizon')=='forward_annual' and 'forward_pe' in result:
        g=value(dict(metrics={'g':growth}),'g')
        if g is not None and g>0:
            result['peg']=dict(result['forward_pe'],value=result['forward_pe']['value']/(g*100),methodology='Forward PE / same-horizon expected EPS growth percent')
    return result
