"""Signal/label separation for reconstructed annual point-in-time universes."""
from datetime import datetime
import math
import numpy as np
import pandas as pd


def features(prices,calendar_days,prior):
    expected=[d for d in calendar_days if d<=prior][-253:]
    if len(expected)<253:return None,'CALENDAR_WARMUP'
    if any(d not in prices['split'] or d not in prices['raw'] for d in expected):return None,'PRIOR_HISTORY_GAP_OR_IPO_WARMUP'
    close=[prices['split'][d]['c'] for d in expected]
    if not all(math.isfinite(x) and x>0 for x in close):return None,'INVALID_PRIOR_PRICE'
    raw=prices['raw'][prior]
    if raw['c']<3:return None,'PRICE_BELOW3'
    adv=sum(prices['raw'][d]['c']*prices['raw'][d]['v'] for d in expected[-20:])/20
    if adv<2e6:return None,'ADV_BELOW2M'
    ma50=sum(close[-50:])/50;ma200=sum(close[-200:])/200
    score=.5*(close[-22]/close[-127]-1+close[-22]/close[-253]-1)
    return dict(close=close[-1],ma50=ma50,ma200=ma200,score=score,adv20=adv,
                eligible=close[-1]>ma50>ma200 and score>0,known_through=prior),None


def issuer_unique(rows):
    used=set();output=[]
    for r in rows:
        issuer=r.get('cik') or r['figi']
        if issuer in used:continue
        output.append(r);used.add(issuer)
    return output


def choose(rows,method):
    eligible=[r for r in rows if r.get('features',{}).get('eligible')]
    if method=='LIQ5':ordered=sorted(eligible,key=lambda r:(-r['features']['adv20'],r['figi']))
    else:ordered=sorted(eligible,key=lambda r:(-r['features']['score'],r['figi']))
    unique=issuer_unique(ordered)
    if method!='EQUAL_ELIGIBLE':unique=unique[:5]
    w=min(.2,1/len(unique)) if unique else 0.
    return [dict(figi=r['figi'],symbol=r['symbol'],weight=w,known_through=r['features']['known_through']) for r in unique]


def outcome(prices,first,last,cash_events,aliases,successors=None):
    if first not in prices['all']:return dict(status='MISSING_ENTRY_PRICE',return_value=None)
    start=prices['all'][first]['o']
    if not math.isfinite(start) or start<=0:return dict(status='INVALID_ENTRY_PRICE',return_value=None)
    # Verified cash mergers override vendor terminal quotes; no stale-price carry.
    events=[e for e in cash_events if e.get('acquiree_symbol') in aliases and first<e.get('effective_date','')<=last]
    if events:
        if len(events)!=1:return dict(status='AMBIGUOUS_TERMINAL_ACTION',return_value=None)
        e=events[0];prior=[d for d in prices['raw'] if d<e['effective_date'] and d in prices['all']]
        if e.get('currency')!='USD' or not prior:
            return dict(status='UNVERIFIED_TERMINAL_PROCEEDS',return_value=None)
        day=max(prior);factor=prices['all'][day]['c']/prices['raw'][day]['c']
        if 'cash_rate' in e:
            successor=(successors or {}).get(e.get('acquirer_symbol'))
            if not successor:return dict(status='SUCCESSOR_QUOTE_MISSING',return_value=None)
            dates=[d for d in successor['raw'] if d>=e['effective_date'] and d in successor['all']]
            if not dates or last not in successor['all']:return dict(status='SUCCESSOR_QUOTE_MISSING',return_value=None)
            converted=min(dates)
            ratio=float(e['acquirer_rate'])/float(e['acquiree_rate'])
            final_equity=ratio*successor['raw'][converted]['o']*successor['all'][last]['c']/successor['all'][converted]['o']
            payoff=(float(e['cash_rate'])+final_equity)*factor
            status='VERIFIED_MIXED_MERGER_ENTITLEMENT_PROXY'
        else:
            if not e.get('rate'):return dict(status='UNVERIFIED_TERMINAL_PROCEEDS',return_value=None)
            payoff=float(e['rate'])*factor;status='VERIFIED_CASH_MERGER_ENTITLEMENT_PROXY'
        return dict(status=status,return_value=payoff/start-1,
                    action_id=e.get('id'),effective_date=e['effective_date'],payable_date=e.get('payable_date'),
                    not_spendable_cash_assumption=True)
    if last not in prices['all']:return dict(status='MISSING_TERMINAL_PRICE',return_value=None)
    value=prices['all'][last]['c']/start-1
    if not math.isfinite(value) or value < -1:return dict(status='INVALID_OUTCOME',return_value=None)
    return dict(status='ADJUSTED_PRICE_RETURN_PROXY',return_value=value)


def diagnostic_return(selected,labels,bps):
    weight=sum(x['weight'] for x in selected);known=0.;unknown=0.
    for x in selected:
        result=labels[x['figi']]['return_value']
        if result is None:unknown+=x['weight']
        else:known+=x['weight']*((1+result)*(1-bps/10000)/(1+bps/10000)-1)
    return dict(return_value=known if unknown==0 else None,unknown_weight=unknown,
                known_contribution=known,mathematical_long_only_lower_bound=known-unknown,
                zero_return_missing_scenario=known-unknown*2*(bps/10000)/(1+bps/10000),
                finite_upper_bound=None if unknown else known,invested_weight=weight,
                cost_policy='Diagnostic monthly buy/sell roundtrip on all weights, not an actual portfolio ledger')


def bootstrap_mean(values,block=3,samples=2000,seed=20261120):
    if len(values)<block:return dict(status='INSUFFICIENT_MONTHS')
    values=np.asarray(values,dtype=float);rng=np.random.default_rng(seed);n=len(values)
    draws=[]
    for _ in range(samples):
        starts=rng.integers(0,n,size=int(np.ceil(n/block)))
        sample=np.concatenate([values[(s+np.arange(block))%n] for s in starts])[:n]
        draws.append(float(sample.mean()))
    low,high=np.quantile(draws,[.025,.975])
    return dict(status='HISTORICAL_PAIRED_BLOCK_BOOTSTRAP_NOT_FUTURE_PROBABILITY',months=n,
                mean_monthly_excess_pct=float(values.mean()*100),lower95_pct=float(low*100),upper95_pct=float(high*100))
