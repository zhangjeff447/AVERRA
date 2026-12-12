"""Same cash/time/cost basis, separate paper accounts, daily economic dedup."""
import copy,math
from datetime import date,datetime
from decimal import Decimal as D
from common import ROOT,read
from paper import account,quantity,nav,snapshot,fill,direct,PaperJournal
from etf.dual.decision import plan as dual_plan,POLICY,POLICY_HASH
from etf.cycle import plan as current_plan
from etf.calendar import exchange,previous_session,ET
MODELS=('fusion','dca','risk_dca','current')
P=read(ROOT/'protocol.json')

def prepare(previous,day,decision,session_actions=None):
    state=copy.deepcopy(previous) if previous else dict(day=day,accounts={m:account() for m in MODELS},funding=[],previous_decision=None)
    if previous and previous['day']==day:return state
    if previous and previous_session(day)!=previous['day']:raise ValueError('missing_forward_session_requires_review')
    amount=P['starting_capital'] if not previous else P['monthly_contribution'] if day[:7]!=previous['day'][:7] else 0
    if amount:state['funding'].append(dict(day=day,amount=amount,available_at=exchange().session_open(day).isoformat(),mode='PREDECLARED_SIMULATED_FLOW'))
    for m,p in state['accounts'].items():
        p['actions']=[]
        if not previous:
            # account() already holds the fixed initial cash.
            weights=decision['weights'] if m=='risk_dca' else P['fixed_dca']
            p['wallet']={s:amount*w for s,w in weights.items()}
        else:
            for pending in list(p['pending']):
                if pending['due']<=day:
                    p['cash']+=pending['amount']
                    if pending['kind']=='sale':p['rotation']+=pending['amount']
                    else:
                        for s,w in P['fixed_dca'].items():p['wallet'][s]+=pending['amount']*w
                    p['pending'].remove(pending)
            if amount:
                p['cash']+=amount
                for s,w in (decision['weights'] if m=='risk_dca' else P['fixed_dca']).items():p['wallet'][s]+=amount*w
    state['day']=day;state['session_actions']=session_actions or {};state['dividend_taxes']={m:0. for m in MODELS}
    for symbol,action in state['session_actions'].items():
        if action.get('split'):raise ValueError('corporate_action_requires_review')
        dividend=action.get('dividend',0.)
        if dividend:
            due=day
            for _ in range(P['dividend_pay_lag_sessions']):due=exchange().next_session(due).strftime('%Y-%m-%d')
            for model,p in state['accounts'].items():
                gross=quantity(p,symbol)*dividend;tax=gross*P['tax_rates']['dividend'];state['dividend_taxes'][model]+=tax
                if gross:p['pending'].append(dict(amount=gross-tax,due=due,kind='dividend'))
                if symbol=='TQQQ':
                    for ex in p['exits']:
                        if ex.get('reentry') is None:ex['distributions_per_share']+=dividend
    return state

def simulate(state,pair,quote,*,observed_at):
    state=copy.deepcopy(state);day=state['day'];q=quote['symbols'];px={s:v['last'] for s,v in q.items()};trades=[];rejections=[];curves={}
    decision=pair['decision'];state['previous_decision']=decision
    for model,p in state['accounts'].items():
        def execute(order,context):
            try:
                record=fill(p,order,px,day,context,observed_at=observed_at,quotes=q);record.update(model=model,slot_key=pair['slot_key'],signal_sealed_at=pair['sealed_at'],quote_feed=quote['feed']);trades.append(record);return record
            except ValueError as e:rejections.append(dict(model=model,decision_id=order.get('decision_id'),reason=str(e)));return None
        context=dict(policy_hash=POLICY_HASH,tqqq_target=POLICY['tqqq_hard_cap'],prior_qqq_close=decision['prior_qqq_close'])
        target=decision['tqqq_target'] if model in ('fusion','risk_dca') else POLICY['tqqq_target']
        extreme=px['QQQ']/float(context['prior_qqq_close'])-1<=-POLICY['qqq_extreme_daily_loss']
        if model!='fusion':
            cap=target if model=='risk_dca' and target<POLICY['tqqq_target'] else POLICY['tqqq_hard_cap']
            if extreme:cap=target=0.
            value=quantity(p,'TQQQ')*px['TQQQ'];n=nav(p,px)
            if value>n*cap+1:
                available=sum(x['quantity'] for x in p['lots']['TQQQ'] if x['settled_at']<=day)
                qty=math.floor(min(available,max(0,quantity(p,'TQQQ')-n*target/px['TQQQ']))*1e6)/1e6
                if qty>0:execute(direct(p,'TQQQ','SELL',qty*px['TQQQ'],day,'SHADOW_RISK_BUDGET_TRIM' if model=='risk_dca' else 'SHADOW_COMMON_CAP_TRIM',q=qty),context)
        if model in ('fusion','current'):
            for _ in range(8):
                snap=snapshot(p,px,day,q);now=datetime.fromisoformat(observed_at).astimezone(ET)
                proposed=(dual_plan(snap,decision,PaperJournal(p),now=now) if model=='fusion' else current_plan(snap,pair['current_signal'],PaperJournal(p),now=now))['selected']
                if not proposed or execute(proposed,proposed.get('risk_context',context)) is None:break
        else:
            rotation=min(p['cash'],p['rotation'])
            for s,w in POLICY['core_weights'].items():
                amount=rotation*w
                if amount>=1:
                    order=direct(p,s,'BUY',amount,day,'DCA_SETTLED_CORE_ROTATION');order['rotation_amount']=str(amount);execute(order,context)
            if model=='risk_dca':context['tqqq_target']=target
            for s in ('SMH','QQQ','TQQQ'):
                amount=min(p['cash']-p['rotation'],p['wallet'][s])
                if s=='TQQQ':amount=min(amount,max(0,nav(p,px)*context['tqqq_target']-quantity(p,s)*px[s]))
                if amount>=1:
                    done=execute(direct(p,s,'BUY',amount,day,'FIXED_CONTRIBUTION' if model=='dca' else 'LAGGED_RISK_DCA_CONTRIBUTION'),context)
                    if done:p['wallet'][s]=max(0,p['wallet'][s]-done['amount']-done['fee'])
        curves[model]=mark(p,px)
    return dict(state=state,trades=trades,rejections=rejections,curves=curves)

def mark(p,prices):
    n=nav(p,prices);cash=p['cash']+sum(x['amount'] for x in p['pending']);tv=quantity(p,'TQQQ')*prices['TQQQ']
    for ex in p['exits']:
        if ex.get('reentry') is None:ex['last_mark']=prices['TQQQ']
        ex['foregone_tqqq_hold_pnl']=ex['quantity']*(ex['last_mark']+ex['distributions_per_share']-ex['price'])
    return dict(nav=n,cash=cash,cash_ratio=cash/n,capital_utilization=1-cash/n,tqqq_value=tv,tqqq_weight=tv/n,
                gross_exposure=(sum(quantity(p,s)*prices[s] for s in prices)+2*tv)/n,quantities={s:quantity(p,s) for s in prices},
                exit_opportunity_cost=sum(x['foregone_tqqq_hold_pnl'] for x in p['exits']),risk_avoidance_gross_estimate=sum(max(0,-x['foregone_tqqq_hold_pnl']) for x in p['exits']),tax_verified=False)
