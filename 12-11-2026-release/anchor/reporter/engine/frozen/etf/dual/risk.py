"""Shared controller for every candidate proposal, reservation and fresh submit.

Core holdings never sell. Risk limits spend only verified own cash; no implicit
borrowing or additional future deposits. Thresholds are frozen research rules.
"""
from decimal import Decimal as D
from .decision import POLICY,POLICY_HASH
from ..cycle import money


def target(a):
    q=a['symbols']['QQQ'];t=a['symbols']['TQQQ']
    vol=float(q['volatility20']);dd=float(t['drawdown60'])
    extreme=(q.get('daily_return',0)<=-POLICY['qqq_extreme_daily_loss'] or vol>=POLICY['extreme_volatility'] or dd>=POLICY['extreme_drawdown'])
    if extreme:return 0.,'EXTREME_TQQQ_EXIT'
    weight=POLICY['tqqq_target'];reason='NORMAL_RISK_BUDGET'
    if vol>POLICY['qqq_volatility_limit']:
        weight*=POLICY['qqq_volatility_limit']/vol;reason='VOLATILITY_BUDGET'
    if dd>=POLICY['tqqq_drawdown_limit']:
        weight=min(weight,POLICY['tqqq_target']/2);reason='DRAWDOWN_BUDGET'
    return weight,reason


def validate(order,snapshot,context):
    if context.get('policy_hash')!=POLICY_HASH:raise ValueError('risk_policy_unverified')
    symbol=order['symbol'];side=order['side']
    if not (symbol in ('SMH','QQQ') and side=='BUY' or symbol=='TQQQ' and side in ('BUY','SELL')):raise ValueError('risk_asset_action_denied')
    if money(snapshot.get('margin_used'))!=0 or money(snapshot.get('projected_margin_used'))!=0:raise ValueError('risk_margin_borrowing')
    amount=money(order['amount']);nav=money(snapshot['net_assets'])
    if nav<=0:raise ValueError('risk_nav_invalid')
    if side=='SELL':
        quantity=money(order.get('quantity'))
        if quantity<=0 or quantity>min(money(snapshot['quantities']['TQQQ']),money(snapshot['sellable']['TQQQ'])):raise ValueError('risk_sell_unavailable')
        return True
    if amount>money(snapshot['safe_cash']):raise ValueError('risk_unverified_or_insufficient_cash')
    current=money(snapshot['values']['TQQQ'])
    cap=min(D(str(POLICY['tqqq_hard_cap'])),D(str(context.get('tqqq_target',POLICY['tqqq_target']))))
    if symbol=='TQQQ':
        prior=context.get('prior_qqq_close') or (snapshot.get('quotes',{}).get('QQQ') or {}).get('previous_close')
        if prior is not None and money(prior)>0 and money(snapshot['quotes']['QQQ']['last'])/money(prior)-1<=-D(str(POLICY['qqq_extreme_daily_loss'])):raise ValueError('risk_intraday_extreme')
        if current+amount>nav*cap+D('.01'):raise ValueError('risk_tqqq_cap')
        gross=sum(money(v) for v in snapshot['values'].values())+2*current+3*amount
        if gross>nav*D(str(POLICY['gross_exposure_cap']))+D('.01'):raise ValueError('risk_gross_exposure')
    elif current>nav*D(str(POLICY['tqqq_hard_cap']))+D('1'):
        raise ValueError('risk_required_trim_first')
    return True
