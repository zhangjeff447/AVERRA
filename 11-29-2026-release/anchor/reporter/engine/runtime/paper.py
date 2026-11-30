"""Incremental hypothetical accounts. Every fill goes through frozen risk.py."""
import copy,math
from datetime import datetime,date,timedelta
from decimal import Decimal as D
from common import ROOT,read
from etf.dual.decision import POLICY,POLICY_HASH,plan as dual_plan
from etf.dual.risk import validate
from etf.cycle import plan as current_plan
from etf.calendar import ET,exchange,settlement_day,previous_session

PROTOCOL=read(ROOT/'protocol.json');SYMBOLS=('SMH','QQQ','TQQQ')
MODELS=('fusion','dca','risk_dca','current')

def account():
    return dict(cash=float(PROTOCOL['starting_capital']),rotation=0.,pending=[],lots={s:[] for s in SYMBOLS},actions=[],exits=[],wallet={s:0. for s in SYMBOLS})
def quantity(p,s):return sum(x['quantity'] for x in p['lots'][s])
def nav(p,px):return p['cash']+sum(x['amount'] for x in p['pending'])+sum(quantity(p,s)*px[s] for s in SYMBOLS)

class PaperJournal:
    def __init__(self,p):self.p=p
    def action_used(self,key,exclude_intent=None):return key in self.p['actions']
    def rotation_available(self,day):return D(str(self.p['rotation']))

def snapshot(p,px,day,quotes=None):
    slip=PROTOCOL['slippage_bps']/10000
    return dict(net_assets=str(nav(p,px)),safe_cash=str(p['cash']),cash_for_weight=str(p['cash']+sum(x['amount'] for x in p['pending'])),margin_used='0',projected_margin_used='0',
                values={s:str(quantity(p,s)*px[s]) for s in SYMBOLS},quantities={s:str(quantity(p,s)) for s in SYMBOLS},
                sellable={s:str(sum(l['quantity'] for l in p['lots'][s] if l['settled_at']<=day)) for s in SYMBOLS},
                quotes={s:dict(last=str(quotes[s]['last'] if quotes else px[s]),ask=str((quotes[s]['ask'] if quotes else px[s])*(1+slip)),bid=str((quotes[s]['bid'] if quotes else px[s])*(1-slip))) for s in SYMBOLS})

def fill(p,proposal,px,day,context,*,observed_at,quotes=None):
    """No external side effects: validate, FIFO account mutation, return record."""
    order=copy.deepcopy(proposal);s=order['symbol'];side=order['side'];fee_rate=PROTOCOL['fee_bps']/10000
    snap=snapshot(p,px,day,quotes)
    if order['decision_id'] in p['actions']:raise ValueError('paper_duplicate_action')
    if side=='BUY':
        amount=min(float(order['amount']),p['cash']/(1+fee_rate));amount=math.floor(amount*100)/100
        if amount<1:raise ValueError('paper_below_minimum')
        order['amount']=str(amount)
    validate(order,snap,context)  # No simulated fill can bypass the controller.
    price=float(snap['quotes'][s]['ask' if side=='BUY' else 'bid'])
    before=quantity(p,s);tax=realized=0.
    if side=='BUY':
        q=math.floor(float(order['amount'])/price*1_000_000)/1_000_000
        amount=q*price;fee=amount*fee_rate
        p['cash']-=amount+fee
        p['lots'][s].append(dict(quantity=q,cost_per_share=(amount+fee)/q,acquired=day,settled_at=settlement_day(datetime.combine(date.fromisoformat(day),datetime.min.time(),ET).replace(hour=9,minute=30).isoformat())))
        if order.get('rotation_amount')!='0' and order.get('rotation_amount') is not None:p['rotation']=max(0.,p['rotation']-amount-fee)
        if s=='TQQQ':
            for ex in p['exits']:
                if ex.get('reentry') is None:ex.update(reentry=day,last_mark=px[s])
    else:
        q=float(order['quantity']);amount=q*price;fee=amount*fee_rate;left=q
        for lot in p['lots'][s]:
            if lot['settled_at']>day:continue
            used=min(left,lot['quantity']);gain=used*(price*(1-fee_rate)-lot['cost_per_share'])
            rate=PROTOCOL['tax_rates']['long_term' if (date.fromisoformat(day)-date.fromisoformat(lot['acquired'])).days>365 else 'short_term']
            tax+=max(0,gain)*rate;realized+=gain;lot['quantity']-=used;left-=used
            if left<1e-8:break
        if left>1e-6:raise ValueError('paper_lot_shortfall')
        p['lots'][s]=[l for l in p['lots'][s] if l['quantity']>1e-8]
        p['pending'].append(dict(amount=amount-fee-tax,due=settlement_day(datetime.combine(date.fromisoformat(day),datetime.min.time(),ET).replace(hour=9,minute=30).isoformat()),kind='sale'))
        if s=='TQQQ':p['exits'].append(dict(date=day,quantity=q,price=price,reentry=None,last_mark=px[s],distributions_per_share=0.,reason=order['reason']))
    p['actions'].append(order['decision_id'])
    if p['cash']<-.000001:raise ValueError('paper_margin_forbidden')
    p['cash']=max(0.,p['cash']);p['rotation']=min(p['rotation'],p['cash'])
    return dict(day=day,symbol=s,side=side,quantity=q,price=price,amount=amount,fee=fee,slippage_cost=q*abs(price-px[s]),tax_estimate=tax,
                realized_pnl=realized,reason=order['reason'],decision_id=order['decision_id'],quantity_before=before,quantity_after=quantity(p,s),
                risk_validated=True,mode='PAPER_ONLY',observed_at=observed_at,modeled_execution_at=observed_at,
                price_basis='post-seal quote observed at receipt; single-venue simulation' if quotes else 'test_reference',
                quote_time=quotes[s]['quotes_at'] if quotes else None,trade_time=quotes[s]['trades_at'] if quotes else None,
                quote_received_at=quotes[s]['quotes_received_at'] if quotes else observed_at,quote_latency_seconds=quotes[s]['quotes_latency_seconds'] if quotes else None,
                explicit_slippage_cost=q*(quotes[s]['ask'] if side=='BUY' else quotes[s]['bid'])*PROTOCOL['slippage_bps']/10000 if quotes else 0.)

def direct(p,s,side,amount,day,reason,*,q=None):
    out=dict(symbol=s,side=side,amount=str(amount),reason=reason,rotation_amount='0',decision_id=':'.join((day,s,side,reason)))
    if q is not None:out['quantity']=str(q)
    return out

