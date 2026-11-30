"""Paired, flow-neutral performance metrics and strictly prospective OOS gate.

This module consumes daily account curves with identical explicit cash flows.
Taxes and costs must already be booked in each curve; unknown taxes prevent a
net-of-tax conclusion. Historical runs after strategy selection are research.
"""
import math,statistics
from datetime import date,datetime,timezone
from .decision import POLICY,POLICY_HASH
from .store import digest


def xirr(flows):
    if not flows or not any(v<0 for _,v in flows) or not any(v>0 for _,v in flows):return None
    origin=date.fromisoformat(flows[0][0])
    times=[((date.fromisoformat(d)-origin).days/365.25,v) for d,v in flows]
    def f(rate):return sum(v/(1+rate)**t for t,v in times)
    low,high=-.9999,10.
    if f(low)*f(high)>0:return None
    for _ in range(120):
        mid=(low+high)/2
        if f(low)*f(mid)<=0:high=mid
        else:low=mid
    return (low+high)/2


def metrics(rows,benchmark=None,trades=None):
    if len(rows)<2:raise ValueError('curve_too_short')
    dates=[r['date'] for r in rows]
    if dates!=sorted(set(dates)):raise ValueError('curve_dates_invalid')
    unit=peak=1.;worst=0.;returns=[];flows=[];cash_ratio=[]
    for i,r in enumerate(rows):
        for k in ('nav','flow','cash','cost','tax'):
            if r.get(k) is not None and (isinstance(r[k],bool) or not math.isfinite(float(r[k]))):raise ValueError('curve_number_invalid')
        if r['nav']<0 or (r['nav']==0 and i!=0) or r['cash']<0 or r['cash']>r['nav'] or r['flow']<0:raise ValueError('curve_balance_invalid')
        flows.append((r['date'],-r['flow']))
        if i:cash_ratio.append(r['cash']/r['nav'] if r['nav'] else 0)
        if i:
            # Contributions are booked at session start before any fills.
            ret=r.get('daily_return',r['nav']/(rows[i-1]['nav']+r['flow'])-1)
            returns.append(ret);unit*=1+ret;peak=max(peak,unit);worst=max(worst,1-unit/peak)
    # The first row is an opening valuation, not free initial capital.
    flows[0]=(rows[0]['date'],-rows[0]['nav']);flows.append((rows[-1]['date'],rows[-1]['nav']))
    sigma=statistics.stdev(returns) if len(returns)>1 else 0
    years=(date.fromisoformat(rows[-1]['date'])-date.fromisoformat(rows[0]['date'])).days/365.25
    annualized=unit**(1/years)-1 if years>0 else None
    downside=math.sqrt(statistics.mean(min(0,r)**2 for r in returns))
    extra={}
    if benchmark is not None:
        if [r['date'] for r in benchmark]!=dates:raise ValueError('benchmark_dates_differ')
        import numpy as np
        x=np.array([r.get('daily_return',r['nav']/(benchmark[i-1]['nav']+r['flow'])-1) for i,r in enumerate(benchmark) if i]);y=np.array(returns)
        if np.var(x)>0:
            X=np.column_stack([np.ones(len(x)),x]);coef=np.linalg.lstsq(X,y,rcond=None)[0];res=y-X@coef;z=X*res[:,None];S=z.T@z
            for lag in range(1,min(6,len(x))):
                cross=z[lag:].T@z[:-lag];S+=(1-lag/6)*(cross+cross.T)
            bread=np.linalg.inv(X.T@X);se=math.sqrt(max(0,(bread@S@bread)[0,0]));extra.update(beta=float(coef[1]),alpha=float(coef[0]*252),alpha_95_interval=[float((coef[0]-1.96*se)*252),float((coef[0]+1.96*se)*252)])
        extra.update(dca_excess_nav=rows[-1]['nav']-benchmark[-1]['nav'],dca_excess_twr=(unit-1)-metrics(benchmark)['twr'],daily_outperformance_rate=float(np.mean(y>x)),cash_drag_estimate_dollars=sum(rows[i-1].get('free_cash',rows[i-1]['cash'])*x[i-1] for i in range(1,len(rows))))
    sales=[t for t in (trades or []) if t['side']=='SELL']
    mean_nav=statistics.mean(r['nav'] for r in rows if r['nav']>0)
    extra.update(total_return=unit-1,annualized_return=annualized,sortino=statistics.mean(returns)/downside*math.sqrt(252) if downside else None,calmar=annualized/worst if worst else None,turnover=sum(r.get('turnover',0) for r in rows)/(2*mean_nav*years) if years else None,win_rate=sum(t['realized_pnl']>0 for t in sales)/len(sales) if sales else None,closed_tqqq_sales=len(sales),cash_drag_note='First-order lagged free-cash opportunity against DCA, not executable alpha',**extra)
    return dict(extra,ending_nav=rows[-1]['nav'],twr=unit-1,max_drawdown=worst,
        sharpe=statistics.mean(returns)/sigma*math.sqrt(252) if sigma else None,xirr=xirr(flows),
        cash_fraction=statistics.mean(cash_ratio),costs=sum(r['cost'] for r in rows),
        modeled_sale_taxes=sum(r.get('tax_estimate',0) for r in rows),
        taxes=sum(r['tax'] for r in rows) if all(r['tax'] is not None for r in rows) else None)


def compare(curves,*,frozen_at,point_in_time,policy_hash=POLICY_HASH,validation=None):
    required={'A','B','fusion','dca','core_dca'}
    if not required.issubset(curves):raise ValueError('five_independent_curves_required')
    base=curves['dca'];flows=[(r['date'],r['flow']) for r in base]
    if any([(r['date'],r['flow']) for r in rows]!=flows for rows in curves.values()):raise ValueError('cashflows_or_dates_differ')
    if any(abs(rows[0]['nav']-base[0]['nav'])>.01 for rows in curves.values()):raise ValueError('initial_capital_differs')
    output={k:metrics(rows,benchmark=base) for k,rows in curves.items()};s=output['fusion'];b=output['dca']
    start=base[0]['date'];sessions=len(base)-1
    from ..calendar import is_session,exchange
    expected=[d.strftime('%Y-%m-%d') for d in exchange().sessions_in_range(base[0]['date'],base[-1]['date'])]
    real_sessions=all(is_session(r['date']) for r in base) and [r['date'] for r in base]==expected
    observed=base[-1]['date']<=datetime.now(timezone.utc).date().isoformat()
    prospective=(observed and real_sessions and policy_hash==POLICY_HASH and frozen_at==POLICY['frozen_at'] and start>=POLICY['prospective_start'] and point_in_time is True)
    # Missing tax lots or rates do not silently become zero tax.
    net=all(v['taxes'] is not None for v in output.values())
    v=validation or {}
    quality=(v.get('price_vintage_verified') is True and v.get('tax_basis_verified') is True and v.get('b_point_in_time_coverage',0)>=.95 and v.get('genuine_holdout') is True and v.get('frozen_before_test') is True)
    risk_matched=(v.get('risk_reference_predeclared') is True and v.get('risk_matched_excess_nav',-1)>0 and v.get('walk_forward_positive_fraction',0)>=.6)
    confidence=s.get('alpha_95_interval') is not None and s['alpha_95_interval'][0]>0
    eligible=(quality and risk_matched and confidence and prospective and net and sessions>=POLICY['min_oos_sessions'] and s['ending_nav']>b['ending_nav']
        and s['max_drawdown']<=b['max_drawdown']+POLICY['max_drawdown_worsening']
        and s['sharpe'] is not None and b['sharpe'] is not None and s['sharpe']>=b['sharpe'])
    return dict(gate_version=2,data_quality_verified=quality,risk_matched_pass=risk_matched,confidence_pass=confidence,policy_hash=policy_hash,start=start,end=base[-1]['date'],sessions=sessions,prospective=prospective,
        eligible=eligible,net_of_tax_verified=net,results=output,excess_nav=s['ending_nav']-b['ending_nav'],
        extra_exposure_reference=b['ending_nav']-output['core_dca']['ending_nav'],curves_hash=digest(curves))
