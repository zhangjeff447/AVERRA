"""Field-level checks; successful HTTP is never proof of complete B coverage."""
from datetime import datetime,date
from urllib.parse import urlparse
import math

def evidence(item,raw_root,fallback=None):
    from pathlib import Path
    from common import sha
    if not isinstance(item,dict):return False
    try:
        p=Path(item.get('raw_path') or fallback)
        return p.resolve().is_relative_to(raw_root.parent.resolve()) and p.is_file() and sha(p)==item.get('raw_sha256')
    except (ValueError,TypeError,OSError):return False

def admission(data,raw_root):
    """Reject invalid new observations before the frozen B worker can use them."""
    import copy
    from etf.dual.agent_b import METRICS
    out=copy.deepcopy(data);cutoff=datetime.fromisoformat(out['cutoff']);rejected=[]
    series={'fed_funds':'DFF','dgs10':'DGS10','dgs2':'DGS2','t10y2y':'T10Y2Y','nfci':'NFCI','inflation_yoy':'CPIAUCSL'}
    groups=[]
    for s,values in out.get('valuations',{}).items():
        for k in METRICS:
            if k in values:groups.append((values,k,100,s,k in ('pe','forward_pe','peg','ps','pb'),None))
    for k,item in out.get('macro',{}).items():groups.append((out['macro'],k,{'inflation_yoy':75,'nfci':21}.get(k,14),None,False,raw_root/(data['date']+'-'+series.get(k,'UNKNOWN')+'.csv')))
    for k,item in out.get('semiconductor',{}).items():groups.append((out['semiconductor'],k,120,None,False,None))
    if 'qqq_volatility' in out.get('leverage',{}):groups.append((out['leverage'],'qqq_volatility',14,'QQQ',False,None))
    for parent,k,age,underlying,positive,fallback in groups:
        item=parent[k];q=field(item,cutoff,age=age,underlying=underlying,positive=positive)
        if q['status']!='PASS' or not evidence(item,raw_root,fallback):
            rejected.append(dict(field=k,underlying=underlying,reasons=q['reasons'] or ['RAW_EVIDENCE_MISMATCH']));del parent[k]
    for s,h in list(out.get('holdings',{}).items()):
        try:
            at=datetime.fromisoformat(h['available_at']);asof=date.fromisoformat(h['as_of'])
            temporal=at.tzinfo is not None and at<=cutoff and 0<=(cutoff.date()-asof).days<=100
            host=urlparse(h.get('source_url','')).hostname or ''
            identity=h.get('underlying')==s and any(host==p or host.endswith('.'+p) for p in PROVIDER_HOSTS.get(h.get('provider'),()))
        except (KeyError,TypeError,ValueError):temporal=identity=False
        if not temporal or not identity or not evidence(h,raw_root):rejected.append(dict(field='holdings',underlying=s,reasons=['HOLDINGS_TIME_IDENTITY_OR_EVIDENCE']));del out['holdings'][s]
    return out,rejected

PROVIDER_HOSTS={'finnhub':('finnhub.io',),'fred':('stlouisfed.org',),'alfred':('stlouisfed.org',),'invesco':('invesco.com',),'vaneck':('vaneck.com',),'nasdaq':('nasdaq.com',),'wsts':('wsts.org',),'sia':('semiconductors.org',),'semi':('semi.org',)}

def field(item,cutoff,*,age,underlying=None,positive=False):
    errors=[];item=item if isinstance(item,dict) else {}
    if not item:return dict(status='MISSING',reasons=['NO_RECORD'],provenance=None)
    try:
        value=item['value'];at=datetime.fromisoformat(item['available_at']);observed=date.fromisoformat(item['as_of'])
        if isinstance(value,bool) or not math.isfinite(float(value)):errors.append('NONFINITE')
        if positive and float(value)<=0:errors.append('NONPOSITIVE_RATIO')
        if at.tzinfo is None or at>cutoff or observed>cutoff.date():errors.append('FUTURE_OR_NAIVE_TIMESTAMP')
        if (cutoff.date()-observed).days>age:errors.append('STALE')
        host=urlparse(item.get('source_url','')).hostname or ''
        if not any(host==h or host.endswith('.'+h) for h in PROVIDER_HOSTS.get(item.get('provider'),())):errors.append('SOURCE_IDENTITY')
        if not item.get('methodology'):errors.append('NO_METHODOLOGY')
        if item.get('vintage_at') and datetime.fromisoformat(item['vintage_at'])>cutoff:errors.append('FUTURE_VINTAGE')
        if underlying and (item.get('underlying')!=underlying or item.get('scope') not in ('fund_underlying','index_underlying')):errors.append('WRONG_UNDERLYING')
        coverage=item.get('coverage',1)
        if isinstance(coverage,bool) or not math.isfinite(float(coverage)) or float(coverage)>1.001:errors.append('INVALID_COVERAGE')
        elif float(coverage)<.999:errors.append('PARTIAL_COVERAGE')
    except (KeyError,ValueError,TypeError):errors.append('INVALID_SCHEMA')
    return dict(status='INVALID' if errors else 'PASS',reasons=errors,provenance=item,
                raw_evidence_present=bool(item.get('raw_sha256')),independently_value_verified=False)

def inspect(data,result,raw_root=None):
    from etf.dual.agent_b import METRICS
    cutoff=datetime.fromisoformat(data['cutoff']);out={};pass_count=total=0
    for underlying in ('SMH','QQQ'):
        raw=result['symbols'][underlying]['provenance'];checks={}
        for name in METRICS:
            checks[name]=field(raw.get(name),cutoff,age=100,underlying=underlying,positive=name in ('pe','forward_pe','peg','ps','pb'))
            if raw_root and checks[name]['status']=='PASS' and not evidence(raw.get(name),raw_root):checks[name].update(status='INVALID',reasons=['RAW_EVIDENCE_MISMATCH'])
            if name=='pe_percentile' and checks[name]['status']=='PASS':
                if raw[name].get('sample_count',0)<36 or raw[name].get('history_years',0)<3 or not 0<=float(raw[name]['value'])<=1:
                    checks[name].update(status='INVALID',reasons=['HISTORY_NOT_COMPARABLE_OR_INSUFFICIENT'])
            total+=1;pass_count+=checks[name]['status']=='PASS'
        holdings=data.get('holdings',{}).get(underlying)
        hstatus='MISSING';hdetails={}
        if isinstance(holdings,dict):
            try:
                entries=holdings['holdings'];weights=[r['weight'] for r in entries]
                valid=all(not isinstance(w,bool) and math.isfinite(w) and w>=0 for w in weights)
                hdetails=dict(count=len(entries),weight_coverage=sum(weights),unique=len({r['symbol'] for r in entries})==len(entries))
                at=datetime.fromisoformat(holdings['available_at']);asof=date.fromisoformat(holdings['as_of'])
                identity=holdings.get('provider') in PROVIDER_HOSTS and bool(holdings.get('source_url')) and holdings.get('underlying')==underlying
                hstatus='PASS' if valid and identity and hdetails['unique'] and .999<=sum(weights)<=1.001 and at.tzinfo and at<=cutoff and 0<=(cutoff.date()-asof).days<=100 else 'INVALID'
                if raw_root and hstatus=='PASS' and not evidence(holdings,raw_root):hstatus='INVALID'
                hdetails.update(source_position_count=holdings.get('source_position_count'),signed_total_known_weight=holdings.get('signed_total_known_weight'),null_weight_positions=holdings.get('null_weight_positions'),financial_metrics_coverage=holdings.get('financial_metrics_coverage'),renormalized=False)
                if sum(weights)<.999:hdetails['reason']='EQUITY_ADR_COVERAGE_BELOW_UNCHANGED_99_9_PERCENT'
            except (KeyError,ValueError,TypeError):hstatus='INVALID'
        checks['holdings']=dict(status=hstatus,details=hdetails,provenance={k:v for k,v in (holdings or {}).items() if k not in ('holdings','source_positions','excluded_positions')})
        total+=1;pass_count+=hstatus=='PASS';out[underlying]=checks
    macro={}
    for name in ('fed_funds','dgs10','dgs2','t10y2y','nfci','inflation_yoy'):
        check=field(data.get('macro',{}).get(name),cutoff,age={'inflation_yoy':75,'nfci':21}.get(name,14))
        item=check['provenance'] or {}
        if raw_root and check['status']=='PASS':
            from common import sha
            series={'fed_funds':'DFF','dgs10':'DGS10','dgs2':'DGS2','t10y2y':'T10Y2Y','nfci':'NFCI','inflation_yoy':'CPIAUCSL'}[name]
            path=raw_root/(data['date']+'-'+series+'.csv')
            if not path.exists() or sha(path)!=item.get('raw_sha256'):check.update(status='INVALID',reasons=['RAW_EVIDENCE_MISMATCH'])
        macro[name]=check;total+=1;pass_count+=check['status']=='PASS'
    sector={}
    for name in ('sales_yoy','inventory_days_yoy','book_to_bill'):
        sector[name]=field(data.get('semiconductor',{}).get(name),cutoff,age=120)
        if raw_root and sector[name]['status']=='PASS' and not evidence(data['semiconductor'][name],raw_root):sector[name].update(status='INVALID',reasons=['RAW_EVIDENCE_MISMATCH'])
        total+=1;pass_count+=sector[name]['status']=='PASS'
    own=field(data.get('leverage',{}).get('qqq_volatility'),cutoff,age=14,underlying='QQQ')
    if raw_root and own['status']=='PASS' and not evidence(data.get('leverage',{}).get('qqq_volatility'),raw_root):own.update(status='INVALID',reasons=['RAW_EVIDENCE_MISMATCH'])
    total+=1;pass_count+=own['status']=='PASS'
    gaps=[u+'.'+k+':'+v['status'] for u,checks in out.items() for k,v in checks.items() if v['status']!='PASS']
    gaps += ['macro.'+k+':'+v['status'] for k,v in macro.items() if v['status']!='PASS']
    gaps += ['semiconductor.'+k+':'+v['status'] for k,v in sector.items() if v['status']!='PASS']
    if own['status']!='PASS':gaps.append('TQQQ.independent_QQQ_risk:'+own['status'])
    quarantine={}
    if raw_root:
        from common import read,sha
        for s in ('SMH','QQQ'):
            p=raw_root/(data['date']+'-'+s+'.json')
            if p.exists():
                raw=read(p);quarantine[s]=dict(raw_sha256=sha(p),payload_present=bool(raw),normalized=False,used_in_analysis=False,
                    note='Raw provider holdings are quarantined until weights, constituent fundamentals and publication times are verified')
    return dict(at=cutoff.isoformat(),status='COMPLETE_SCHEMA' if not gaps else 'NEEDS_DATA',passed=pass_count,total=total,coverage=pass_count/total,
                valuations=out,macro=macro,semiconductor=sector,tqqq_underlying='QQQ',tqqq_independent_risk=own,gaps=gaps,
                raw_holdings_quarantine=quarantine,earnings_horizon_validation='REQUIRES_PROVIDER_EVIDENCE',historical_holdings_vintage_validation='REQUIRES_PROVIDER_EVIDENCE',
                provenance_note='Schema, freshness and raw hashes are checked; valuation accuracy, earnings horizon, historical composition and publication vintages still require provider verification. No promotion from this status alone.')
