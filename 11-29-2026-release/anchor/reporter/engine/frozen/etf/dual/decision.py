"""Fusion sees sealed outputs only. Account risk is rechecked on every replan."""
import json
from pathlib import Path
from decimal import Decimal as D
from ..cycle import money,down,SYMBOLS
from .store import digest
POLICY=json.loads(Path(__file__).with_name('policy.json').read_text())
POLICY_HASH=digest(POLICY)


def fuse(a,b,evidence=None,previous=None):
    if a['agent']!='A' or b['agent']!='B' or a['date']!=b['date']:raise ValueError('independent_result_pair_invalid')
    if a['provider'] not in ('yahoo','robinhood') or b['platform']!=POLICY['b_platform']:raise ValueError('provider_separation_invalid')
    from .risk import target
    tqqq_target,risk_reason=target(a)
    risk=tqqq_target==0
    weights=dict(POLICY['dca_weights'])
    core=1-tqqq_target
    weights.update(SMH=core*6/7,QQQ=core/7,TQQQ=tqqq_target)
    # The performance gate is computed from a frozen prospective paired replay.
    e=evidence or {};validated=(e.get('policy_hash')==POLICY_HASH and e.get('eligible') is True and e.get('gate_version')==2 and e.get('data_quality_verified') is True and e.get('risk_matched_pass') is True and e.get('confidence_pass') is True
        and e.get('prospective') is True and e.get('net_of_tax_verified') is True
        and e.get('start','')>=POLICY['prospective_start'] and e.get('end','9999')<=a['date']
        and e.get('sessions',0)>=POLICY['min_oos_sessions'])
    mode='BUY_NORMAL';multiplier=1.0
    if validated and all(v['complete'] for v in b['symbols'].values()):
        votes=[(a['symbols'][s]['vote'],b['symbols'][s]['vote']) for s in ('SMH','QQQ')]
        if all(x==('BUY_LESS','BUY_LESS') for x in votes):mode='BUY_LESS';multiplier=.5
        elif all(x==('BUY_MORE','BUY_MORE') for x in votes):mode='BUY_MORE'
    streak=(previous or {}).get('less_streak',0) if mode=='BUY_LESS' else 0
    if streak>=POLICY['max_wait_sessions']:mode='BUY_NORMAL';multiplier=1.;streak=0
    elif mode=='BUY_LESS':streak+=1
    return dict(prior_qqq_close=a['symbols']['QQQ'].get('last_raw_close'),tqqq_target=tqqq_target,risk_reason=risk_reason,b_status='READY' if all(v['complete'] for v in b['symbols'].values()) else 'NEEDS_DATA',less_streak=streak,version=POLICY['version'],policy_hash=POLICY_HASH,date=a['date'],mode=mode,
        budget_multiplier=multiplier,weights=weights,tqqq_exit=risk,
        reason=risk_reason if tqqq_target<POLICY['tqqq_target'] else 'DUAL_AGREEMENT' if mode!='BUY_NORMAL' else 'DCA_INSUFFICIENT_OOS_EVIDENCE',
        a_hash=digest(a),b_hash=digest(b),evidence_hash=digest(e))


def plan(snapshot,decision,journal,*,now,exclude_intent=None):
    from ..calendar import ET
    from .risk import validate
    if decision['policy_hash']!=POLICY_HASH:raise ValueError('decision_policy_changed')
    day=now.astimezone(ET).date().isoformat();nav=money(snapshot['net_assets']);cash=money(snapshot['safe_cash'])
    values={s:money(snapshot['values'][s]) for s in SYMBOLS};selected=None
    prior=decision.get('prior_qqq_close')
    intraday=prior is not None and money(prior)>0 and money(snapshot['quotes']['QQQ']['last'])/money(prior)-1<=-D(str(POLICY['qqq_extreme_daily_loss']))
    effective_target=0 if intraday else decision.get('tqqq_target',0 if decision['tqqq_exit'] else POLICY['tqqq_target'])
    def candidate(symbol,side,amount,reason,quantity=None):
        order=dict(symbol=symbol,side=side,amount=str(down(amount)),reason=reason,policy_version=POLICY['version'],strategy_policy_hash=POLICY_HASH,rotation_amount='0',
            price=snapshot['quotes'][symbol]['bid' if side=='SELL' else 'ask'])
        if quantity is not None:order['quantity']=str(quantity)
        order['risk_context']=dict(policy_hash=POLICY_HASH,tqqq_target=effective_target,prior_qqq_close=prior)
        order['decision_id']=':'.join((day,symbol,side,reason))
        if money(order['amount'])<1 or journal.action_used(order['decision_id'],exclude_intent=exclude_intent):return None
        validate(order,snapshot,order['risk_context'])
        return order
    # A hard cap is enforced every cycle, rather than just weekly.
    cap=min(D(str(POLICY['tqqq_hard_cap'])),(D(str(POLICY['gross_exposure_cap']))-1)/2)
    target=D(str(effective_target))
    cap=min(cap,target if target<D(str(POLICY['tqqq_target'])) else cap)
    if values['TQQQ']>0 and (decision['tqqq_exit'] or intraday or values['TQQQ']>nav*cap):
        last=money(snapshot['quotes']['TQQQ']['last']);bid=money(snapshot['quotes']['TQQQ']['bid'])
        required=max(D(0),money(snapshot['quantities']['TQQQ'])-nav*target/last)
        qty=min(money(snapshot['sellable']['TQQQ']),required)
        qty=qty.quantize(D('.000001'),rounding=__import__('decimal').ROUND_DOWN)
        if qty>0:selected=candidate('TQQQ','SELL',qty*bid,'DUAL_INTRADAY_EXIT' if intraday else 'DUAL_RISK_EXIT' if decision['tqqq_exit'] else 'DUAL_HARD_CAP_TRIM',qty)
        # Do not buy if a material risk sale is blocked or already attempted.
        if required*bid>=1:return dict(selected=selected,reason=selected['reason'] if selected else 'WAIT_RISK_SALE',phase='DEFENSIVE',dual=decision,safe_cash=snapshot['safe_cash'])
    rotation=min(cash,journal.rotation_available(day))
    if rotation>=1:
        gaps={s:max(D(0),nav*D(str(POLICY['core_weights'][s]))-values[s]) for s in ('SMH','QQQ')}
        total=sum(gaps.values())
        for s in sorted(gaps,key=gaps.get,reverse=True):
            amount=min(gaps[s],rotation*gaps[s]/total) if total else D(0)
            selected=candidate(s,'BUY',amount,'DUAL_ROTATION_TO_CORE')
            if selected:
                selected['rotation_amount']=selected['amount']
                return dict(selected=selected,reason=selected['reason'],phase='DEFENSIVE' if decision['tqqq_exit'] else 'ATTACK',dual=decision,safe_cash=snapshot['safe_cash'])
    mode=decision['mode']
    deferred=money(snapshot.get('verified_deferred_cash','0')) if snapshot.get('deferred_cash_verified') is True else D(0)
    if deferred>cash:raise ValueError('deferred_cash_unreconciled')
    if mode=='BUY_MORE' and deferred<=0:mode='BUY_NORMAL'
    budget=max(D(0),cash-rotation)*min(D(1),money(decision['budget_multiplier']))
    gaps={s:max(D(0),nav*D(str(decision['weights'][s]))-values[s]) for s in SYMBOLS}
    # Value purchases at conservative ask and enforce gross exposure <= 1.70.
    gaps['TQQQ']=min(gaps['TQQQ'],max(D(0),(nav*D(str(POLICY['gross_exposure_cap']))-sum(values.values())-2*values['TQQQ'])/3),max(D(0),nav*cap-values['TQQQ']))
    denom=sum(gaps.values())
    for s in sorted(SYMBOLS,key=lambda s:gaps[s],reverse=True):
        amount=min(gaps[s],budget*gaps[s]/denom) if denom else D(0)
        selected=candidate(s,'BUY',amount,'DUAL_'+mode)
        if selected:break
    return dict(selected=selected,reason=selected['reason'] if selected else 'WAIT_NO_VERIFIED_CASH_OR_ACTION_USED',phase='DEFENSIVE' if decision['tqqq_exit'] else 'ATTACK',
        dual=decision,safe_cash=snapshot['safe_cash'],net_assets=snapshot['net_assets'])
