"""Separate report-only B observations; never changes analyst votes or permissions."""
from datetime import datetime,date
import math
from urllib.parse import urlparse

METRICS=('pe','forward_pe','peg','pe_percentile','earnings_growth','ps','pb','fcf_yield')
NAMES=dict(pe='历史市盈率',forward_pe='远期市盈率',peg='PEG',pe_percentile='估值历史分位',
           earnings_growth='盈利增长',ps='市销率',pb='市净率',fcf_yield='自由现金流收益率')


def number(value):
    if value is None or isinstance(value,bool):return None
    try:
        value=float(value)
        return value if math.isfinite(value) else None
    except (ValueError,TypeError):return None


def coverage(snapshot,cutoff):
    """Absolute NAV weights, never renormalize missing companies away."""
    keys=('pe','forward_pe','earnings_growth','ps','pb','fcf_yield')
    result={k:0. for k in keys}
    holdings=(snapshot or {}).get('holdings',[])
    if len({h.get('symbol') for h in holdings})!=len(holdings):return result
    weights=[number(h.get('weight')) for h in holdings]
    if any(w is None or w<0 for w in weights) or sum(weights)>1.001:return result
    for holding in holdings:
        weight=number(holding.get('weight'))
        if weight is None or not 0<=weight<=1:continue
        for key in keys:
            item=holding.get('metrics',{}).get(key,{})
            try:
                at=datetime.fromisoformat(item['available_at']);observed=date.fromisoformat(item['as_of'])
                valid=at.tzinfo is not None and at<=cutoff and 0<=(cutoff.date()-observed).days<=100
                value=number(item.get('value'))
                valid=valid and value is not None and (key in ('earnings_growth','fcf_yield') or value>0)
                valid=valid and item.get('provider') in ('finnhub','invesco','vaneck','nasdaq') and item.get('source_url') and item.get('methodology')
                if valid:result[key]+=weight
            except (KeyError,ValueError,TypeError):continue
    return result


def build(b,*,data=None,context=None,cutoff=None):
    """Consumes admitted B output and B-only metadata after both original seals."""
    data=data or {};context=context or {}
    cutoff=datetime.fromisoformat(cutoff or data.get('cutoff') or b['date']+'T23:59:59+00:00')
    if cutoff.tzinfo is None:raise ValueError('component_cutoff_timezone_missing')
    macro={k:number(v.get('value')) for k,v in b.get('macro',{}).items()}
    required=('fed_funds','dgs10','dgs2','inflation_yoy')
    macro_complete=all(macro.get(k) is not None for k in required)
    # Same existing B pressure condition, now observable without valuation completeness.
    pressure=macro_complete and ((macro.get('nfci') or 0)>.5 or macro['inflation_yoy']>5 and macro['fed_funds']>4)
    pressure_view='PRESSURE' if pressure else 'PARTIAL_PRESSURE_CHECK' if macro_complete and macro.get('nfci') is None else 'NO_EXISTING_PRESSURE_TRIGGER' if macro_complete else 'UNDETERMINED'
    result=dict(version=1,report_only=True,enhanced_buy_authorized=False,
        macro=dict(status='AVAILABLE' if macro_complete else 'PARTIAL' if any(v is not None for v in macro.values()) else 'MISSING',
                   assessment=pressure_view,
                   observations=macro,missing=[k for k in required if macro.get(k) is None]),
        valuations={})
    for symbol in ('QQQ','SMH'):
        old=b['symbols'][symbol]
        values={k:number(old.get('values',{}).get(k)) for k in METRICS}
        for k in ('pe','forward_pe','peg','ps','pb'):
            if values[k] is not None and values[k]<=0:values[k]=None
        if values['pe_percentile'] is not None and not 0<=values['pe_percentile']<=1:values['pe_percentile']=None
        usable={k:v for k,v in values.items() if v is not None};missing=[k for k,v in values.items() if v is None]
        h=data.get('holdings',{}).get(symbol);raw=old.get('provenance',{})
        history=raw.get('pe_history',[]);months=set()
        for x in history:
            try:
                at=datetime.fromisoformat(x['available_at']);observed=date.fromisoformat(x['as_of'])
                if (at.tzinfo is not None and at<=cutoff and observed<=cutoff.date() and number(x.get('value')) is not None
                    and x.get('underlying')==symbol and x.get('methodology')==(raw.get('pe') or {}).get('methodology')
                    and x['as_of']<(raw.get('pe') or {}).get('as_of','')):months.add(x['as_of'][:7])
            except (KeyError,ValueError,TypeError):continue
        item=dict(status='AVAILABLE' if not missing else 'PARTIAL' if usable else 'MISSING',
            usable=usable,missing=missing,assessment='NO_COMPARABLE_VALUATION_CONCLUSION',
            holdings_available=h is not None,financial_coverage_by_metric=coverage(h,cutoff),
            comparable_history_months=len(months),history_required_months=36,
            complete_legacy_evidence=old.get('complete') is True,source_dates={k:v.get('as_of') for k,v in raw.items() if k in usable and isinstance(v,dict)})
        item['gap_reasons']={k:'NO_ADMITTED_COMPARABLE_SOURCE' for k in missing}
        if 'pe_percentile' in missing:item['gap_reasons']['pe_percentile']='COMPARABLE_HISTORY_INSUFFICIENT'
        if h and not any(item['financial_coverage_by_metric'].values()):
            for k in ('earnings_growth','ps','fcf_yield'):
                if k in missing:item['gap_reasons'][k]='CONSTITUENT_FINANCIALS_NOT_POPULATED'
        q=context.get(symbol,{});receipt=q.get('source',{});reported=False
        try:
            at=datetime.fromisoformat(receipt['retrieved_at']);observed=date.fromisoformat(q['as_of'])
            host=urlparse(receipt['source_url']).hostname or ''
            same_receipt=any(isinstance(v,dict) and v.get('raw_sha256')==receipt.get('sha256') and
                v.get('source_url')==receipt['source_url'] for k,v in raw.items() if k in usable)
            reported=(symbol=='QQQ' and number(q.get('reported_pe')) is not None and number(q['reported_pe'])>0 and
                at.tzinfo is not None and at<=cutoff and 0<=(cutoff.date()-observed).days<=100 and
                (host=='invesco.com' or host.endswith('.invesco.com')) and bool(receipt.get('sha256')) and same_receipt)
        except (KeyError,ValueError,TypeError):pass
        if reported:
            item['reported_pe_context']=dict(value=number(q['reported_pe']),as_of=q.get('as_of'),
                status='REPORTED_HORIZON_UNVERIFIED',used_as_trailing_pe=False,
                source_url=q.get('source',{}).get('source_url'))
            if 'pe' in missing:item['gap_reasons']['pe']='REPORTED_HORIZON_UNVERIFIED'
        result['valuations'][symbol]=item
    sector={k:number(v.get('value')) for k,v in b.get('semiconductor',{}).items() if isinstance(v,dict)}
    sales=sector.get('sales_yoy');inventory=sector.get('inventory_days_yoy')
    ready=sales is not None and inventory is not None
    result['semiconductor']=dict(status='AVAILABLE' if ready else 'PARTIAL' if any(v is not None for v in sector.values()) else 'MISSING',
        observations=sector,sales_direction='GROWING' if sales is not None and sales>0 else 'CONTRACTING' if sales is not None and sales<0 else 'FLAT' if sales==0 else 'UNKNOWN',
        cycle='EXPANSION' if ready and sales>0 and inventory<=0 else 'CONTRACTION' if ready and sales<0 and inventory>0 else 'MIXED' if ready else 'UNDETERMINED',
        missing=[k for k in ('sales_yoy','inventory_days_yoy') if sector.get(k) is None])
    sale_receipt=(b.get('semiconductor',{}).get('sales_yoy') or {}).get('provenance') or {}
    if sales is not None and sale_receipt.get('as_of') and sale_receipt.get('published_at'):
        result['semiconductor']['sales_as_of']=sale_receipt['as_of']
        result['semiconductor']['sales_published_at']=sale_receipt['published_at']
    result['tqqq']=dict(valuation_underlying='QQQ',risk=b.get('tqqq_risk',{}).get('status','NEEDS_INDEPENDENT_DATA'),
                        limitation='Underlying valuation is not a daily-reset leveraged-return forecast')
    result['performance']=dict(status='NOT_VERIFIED',scope='Separate prospective risk-matched net-of-cost/tax evaluation',
                               minimum_oos_sessions=252,automatic_promotion=False)
    return result


def render(result):
    macro=result['macro'];state={'AVAILABLE':'可用','PARTIAL':'部分可用','MISSING':'待补数据'}
    lines=['宏观：'+state[macro['status']]+'；'+('触发现有压力条件' if macro['assessment']=='PRESSURE' else '未触发现有压力条件' if macro['assessment']=='NO_EXISTING_PRESSURE_TRIGGER' else '暂不作完整判断')]
    observations=macro['observations'];facts=[]
    for key,label,unit in [('fed_funds','政策利率','%'),('dgs10','10年美债','%'),('inflation_yoy','通胀同比','%'),('nfci','金融压力','')]:
        if observations.get(key) is not None:facts.append(label+format(observations[key],'.2f')+unit)
    if facts:lines.append('｜'.join(facts))
    for symbol,item in result['valuations'].items():
        fields=[]
        for key in ('pe','forward_pe','pb'):
            if key in item['usable']:fields.append(NAMES[key]+format(item['usable'][key],'.2f'))
        lines.append(symbol+'估值：'+state[item['status']]+'（'+str(len(item['usable']))+'/8）；'+('，'.join(fields) or '暂无已准入指标'))
        if item.get('reported_pe_context'):
            lines.append('QQQ已发布市盈率'+format(item['reported_pe_context']['value'],'.2f')+'：盈利口径待核实，未当作历史市盈率')
        lines.append('缺项：'+('、'.join(NAMES[k] for k in item['missing']) or '无')+'；暂不判断便宜或昂贵')
        if item['source_dates']:lines.append('估值日期：'+'／'.join(sorted(set(str(d) for d in item['source_dates'].values()))))
        if 'pe_percentile' in item['missing']:lines.append('可比历史估值：'+str(item['comparable_history_months'])+'/36个月（同月不重复计数）')
        if item['holdings_available']:
            c=item['financial_coverage_by_metric']
            lines.append('成分股财务覆盖（NAV）：盈利增长 '+format(c['earnings_growth']*100,'.1f')+'%／收入估值 '+format(c['ps']*100,'.1f')+'%／现金流 '+format(c['fcf_yield']*100,'.1f')+'%')
    s=result['semiconductor'];sales=s['observations'].get('sales_yoy')
    lines.append('半导体：'+state[s['status']]+('；销售同比 '+format(sales,'+.1f')+'%' if sales is not None else '')+
        ('；缺库存变化，周期未定' if 'inventory_days_yoy' in s['missing'] else '；周期 '+{'EXPANSION':'扩张','CONTRACTION':'收缩','MIXED':'混合','UNDETERMINED':'未定'}[s['cycle']]))
    lines.append('TQQQ：估值参考QQQ；杠杆风险数据'+('可用' if result['tqqq']['risk']=='AVAILABLE' else '待补')+'，不由估值替代')
    if result['semiconductor'].get('sales_as_of'):
        s=result['semiconductor']
        lines.append('芯片销售数据｜'+s['sales_as_of'][:7]+' · 发布 '+s['sales_published_at'][:10])
    return lines
