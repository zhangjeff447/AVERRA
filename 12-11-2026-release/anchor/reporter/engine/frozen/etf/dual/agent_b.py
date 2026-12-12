"""Macro/valuation analyst. No price history, A output, account or broker access."""
from datetime import datetime,date
import math
METRICS=('pe','forward_pe','peg','pe_percentile','earnings_growth','ps','pb','fcf_yield')
PROVIDERS={'finnhub','fred','alfred','invesco','vaneck','wsts','sia','semi','nasdaq'}


def metric(item,cutoff,underlying,*,macro=False,max_age=None):
    if not isinstance(item,dict):return None
    try:
        available=datetime.fromisoformat(item['available_at']);observed=date.fromisoformat(item['as_of'])
        value=item['value']
        if isinstance(value,bool) or not math.isfinite(float(value)):return None
        if available.tzinfo is None or available>cutoff or observed>cutoff.date():return None
        if item.get('vintage_at') and datetime.fromisoformat(item['vintage_at'])>cutoff:return None
        if (cutoff.date()-observed).days>(max_age if max_age is not None else 14 if macro else 100):return None
        if item['provider'] not in PROVIDERS or not item.get('source_url') or not item.get('methodology'):return None
        if not macro and (item.get('scope') not in ('fund_underlying','index_underlying') or item.get('underlying')!=underlying):return None
        return float(value)
    except (ValueError,TypeError,KeyError):return None


def historical_percentile(raw,cutoff,underlying,pe):
    if pe is None:return None
    basis=raw.get('pe',{}).get('methodology');months={}
    for item in raw.get('pe_history',[]):
        value=metric(item,cutoff,underlying,max_age=3650)
        if value is None or value<=0 or item.get('methodology')!=basis:continue
        if item['as_of']>=raw['pe']['as_of']:continue
        month=item['as_of'][:7]
        if month not in months or item['as_of']>months[month][0]:months[month]=(item['as_of'],value)
    rows=sorted(months.values())
    if len(rows)<36 or (date.fromisoformat(raw['pe']['as_of'])-date.fromisoformat(rows[0][0])).days<1095:return None
    return sum((1 if x<pe else .5 if x==pe else 0) for _,x in rows)/len(rows)


def analyze(data):
    cutoff=datetime.fromisoformat(data['cutoff'])
    if cutoff.tzinfo is None:raise ValueError('b_cutoff_timezone_missing')
    if set(data)-{'date','cutoff','valuations','macro','platform','reference_commit','holdings','semiconductor','leverage'}:raise ValueError('b_unexpected_input')
    if data['platform']!='Open-Dev-Society/OpenStock':raise ValueError('b_platform_invalid')
    out=dict(agent='B',date=data['date'],platform=data['platform'],symbols={},macro={})
    for name in ('fed_funds','dgs10','dgs2','t10y2y','nfci','inflation_yoy'):
        item=data.get('macro',{}).get(name);out['macro'][name]=dict(value=metric(item,cutoff,'',macro=True,max_age={'inflation_yoy':75,'nfci':21}.get(name,14)),provenance=item)
    macro_ok=all(out['macro'][k]['value'] is not None for k in ('fed_funds','dgs10','dgs2','inflation_yoy'))
    macro_stress=macro_ok and ((out['macro']['nfci']['value'] or 0)>.5 or out['macro']['inflation_yoy']['value']>5 and out['macro']['fed_funds']['value']>4)
    sector=data.get('semiconductor',{});out['semiconductor']={}
    for name in ('sales_yoy','inventory_days_yoy','book_to_bill'):
        item=sector.get(name);out['semiconductor'][name]=dict(value=metric(item,cutoff,'',macro=True,max_age=120),provenance=item)
    sales=out['semiconductor']['sales_yoy']['value'];inventory=out['semiconductor']['inventory_days_yoy']['value']
    out['semiconductor']['cycle']='UNKNOWN' if sales is None or inventory is None else 'EXPANSION' if sales>0 and inventory<=0 else 'CONTRACTION' if sales<0 and inventory>0 else 'MIXED'
    from .fundamentals import aggregate
    for symbol in ('SMH','QQQ','TQQQ'):
        underlying='QQQ' if symbol=='TQQQ' else symbol;raw=dict(data.get('valuations',{}).get(underlying,{}))
        derived=aggregate(data.get('holdings',{}).get(underlying),underlying,cutoff)
        for key,item in derived.items():raw.setdefault(key,item)
        values={k:metric(raw.get(k),cutoff,underlying) for k in METRICS}
        for name in ('pe','forward_pe','peg','ps','pb'):
            if values[name] is not None and values[name]<=0:values[name]=None
        if values['pe_percentile'] is not None and not 0<=values['pe_percentile']<=1:values['pe_percentile']=None
        # A percentile must document a comparable, point-in-time series.
        hist=raw.get('pe_percentile') or {}
        if hist.get('sample_count',0)<36 or hist.get('history_years',0)<3:values['pe_percentile']=None
        if values['pe_percentile'] is None:
            values['pe_percentile']=historical_percentile(raw,cutoff,underlying,values['pe'])
        sector_ok=underlying!='SMH' or all(out['semiconductor'][k]['value'] is not None for k in ('sales_yoy','inventory_days_yoy'))
        complete=macro_ok and sector_ok and all(values[k] is not None and (raw.get(k) or {}).get('coverage',1)>=.999 for k in METRICS)
        vote='BUY_NORMAL'
        if complete:
            if macro_stress or underlying=='SMH' and out['semiconductor']['cycle']=='CONTRACTION' or values['pe_percentile']>.9 and values['earnings_growth']<=0:vote='BUY_LESS'
            elif values['pe_percentile']<.3 and values['earnings_growth']>0 and values['forward_pe']<values['pe'] and values['peg']<1.5:vote='BUY_MORE'
        out['symbols'][symbol]=dict(macro_complete=macro_ok,sector_complete=sector_ok,underlying=underlying,values=values,provenance=raw,complete=complete,vote=vote,
            missing=[k for k,v in values.items() if v is None])
    leverage=data.get('leverage',{})
    own_vol=metric(leverage.get('qqq_volatility'),cutoff,'QQQ')
    out['tqqq_risk']=dict(status='NEEDS_INDEPENDENT_DATA' if own_vol is None else 'AVAILABLE',daily_leverage=3,qqq_volatility=own_vol,variance_drag_estimate=3*own_vol**2 if own_vol is not None else None,note='Daily-reset variance approximation, not a return forecast',provenance=leverage)
    return out
