"""Read-only descriptive forward report. No data fetch, tuning or promotion."""
import json,math,statistics
from common import atomic,utcnow
from intraday_store import latest

def build(db,state):
    observations=[];latest_quality=None
    for payload, in db.execute('SELECT payload FROM observations ORDER BY key'):
        value=json.loads(payload)
        if 'quality' in value:latest_quality=value['quality']
        # Keep only daily curves and compact status, not years of analyst payloads.
        compact={k:v for k,v in value.items() if k in ('key','status','reason')}
        if value['status']=='CLOSE_RECONCILED':compact['curves']=value['curves']
        observations.append(compact)
    closes=[r for r in observations if r['status']=='CLOSE_RECONCILED'];current=latest(db)
    result=dict(at=utcnow(),mode='INDEPENDENT_INTRADAY_SHADOW_CANDIDATE',sessions=len(closes),observations=len(observations),real_orders=0,automatic_promotion=False,forward_inference='INSUFFICIENT_EVIDENCE',critical_events=[dict(key=r['key'],reason=r.get('reason')) for r in observations if r['status']=='BLOCKED'],performance={})
    for model in ('fusion','dca','risk_dca','current'):
        rows=[r['curves'][model] for r in closes]
        if not rows:continue
        rets=[r['daily_return'] for r in rows];unit=peak=1.;dd=0.
        for ret in rets:unit*=1+ret;peak=max(peak,unit);dd=max(dd,1-unit/peak)
        sigma=statistics.stdev(rets) if len(rets)>1 else 0
        down=math.sqrt(statistics.mean(min(0,r)**2 for r in rets));pnl=rows[-1]['nav']-closes[-1]['curves']['dca']['nav']
        result['performance'][model]=dict(nav=rows[-1]['nav'],total_twr=unit-1,max_drawdown=dd,cash_ratio=rows[-1]['cash_ratio'],capital_utilization=rows[-1]['capital_utilization'],tqqq_weight=rows[-1]['tqqq_weight'],gross_exposure=rows[-1]['gross_exposure'],dca_excess_nav=pnl,costs=sum(r['cost'] for r in rows),estimated_taxes=sum(r['tax'] for r in rows),sharpe=statistics.mean(rets)/sigma*math.sqrt(252) if sigma else None,sortino=statistics.mean(rets)/down*math.sqrt(252) if down else None,tax_verified=False)
    if closes:
        gaps=[abs(r['curves']['fusion']['gross_exposure']-r['curves']['risk_dca']['gross_exposure']) for r in closes]
        result['risk_matching']=dict(mean_absolute_gross_gap=statistics.mean(gaps),exact_realized_risk_match=False,fusion_minus_risk_dca_nav=closes[-1]['curves']['fusion']['nav']-closes[-1]['curves']['risk_dca']['nav'])
    result['tqqq_exits']=current['accounts']['fusion']['exits'] if current else []
    result['latest_quality']=latest_quality
    result['network']=[dict(day=d,provider=p,attempts=n) for d,p,n in db.execute('SELECT day,provider,n FROM network ORDER BY day,provider')]
    result['limits']=['IEX single-venue reference, not consolidated live execution','after-seal bid/ask+fixed adverse3bp; no order-book fill guarantee','TQQQ exit opportunity cost/avoided gross losses exclude alternative holding returns','No retrospective reconstruction of intraday signals or trades','No efficacy conclusion from tests or interface responses']
    atomic(state/'reports/latest.json',result);(state/'reports/latest.md').write_text('# ETF Dual v3.2 Intraday Shadow\n\n'+json.dumps(result,ensure_ascii=False,indent=2)+'\n');return result
