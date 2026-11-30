import copy,pytest
from helpers import pair,qualified,NOW,DAY,market
from intraday_accounts import prepare,simulate,mark,MODELS
from paper import account,snapshot,quantity,fill
from etf.dual.decision import POLICY_HASH

def test_all_models_identical_capital_and_nonnegative_cash():
    decision=pair();state=prepare(None,DAY,decision['decision'],market()['session_actions'])
    assert {p['cash'] for p in state['accounts'].values()}=={10000.}
    out=simulate(state,decision,qualified(),observed_at=NOW)
    assert out['trades'] and all(t['risk_validated'] for t in out['trades'])
    assert all(p['cash']>=0 for p in out['state']['accounts'].values())
    assert all(c['tqqq_weight']<=.35 and c['gross_exposure']<=1.7 for c in out['curves'].values())
    assert all(t['modeled_execution_at']==NOW and t['quote_time'] and t['explicit_slippage_cost']>0 for t in out['trades'])

def test_three_windows_do_not_reset_actions_or_duplicate_capital():
    pa=pair();first=simulate(prepare(None,DAY,pa['decision']),pa,qualified(),observed_at=NOW)
    second=simulate(prepare(first['state'],DAY,pa['decision']),{**pa,'slot_key':DAY+':12:30'},qualified(),observed_at=NOW)
    third=simulate(prepare(second['state'],DAY,pa['decision']),{**pa,'slot_key':DAY+':15:30'},qualified(),observed_at=NOW)
    alltrades=first['trades']+second['trades']+third['trades'];ids=[(t['model'],t['decision_id']) for t in alltrades]
    assert len(ids)==len(set(ids));assert len(third['state']['funding'])==1
    assert len(third['state']['accounts']['dca']['actions'])==3

def test_monthly_flow_once_and_settlement_not_early():
    p=pair();state=prepare(None,'2026-10-30',p['decision']);state['accounts']['dca']['pending']=[dict(amount=25,due='2026-11-03',kind='sale')]
    s=prepare(state,'2026-11-02',p['decision']);cash=s['accounts']['dca']['cash'];again=prepare(s,'2026-11-02',p['decision'])
    assert cash==10300 and again['accounts']['dca']['cash']==cash and len(s['funding'])==2
    nxt=prepare(s,'2026-11-03',p['decision']);assert nxt['accounts']['dca']['cash']==10325

def test_dividend_once_and_split_persists_review():
    pa=pair();state=prepare(None,'2026-10-19',pa['decision']);p=state['accounts']['dca'];p['lots']['QQQ']=[dict(quantity=10,cost_per_share=100,acquired='2026-10-15',settled_at='2026-10-16')]
    s=prepare(state,DAY,pa['decision'],{'QQQ':dict(dividend=1,split=0)})
    assert s['accounts']['dca']['pending'][0]['amount']==7
    again=prepare(s,DAY,pa['decision'],{'QQQ':dict(dividend=1,split=0)});assert len(again['accounts']['dca']['pending'])==1
    with pytest.raises(ValueError,match='corporate_action'):prepare(state,DAY,pa['decision'],{'TQQQ':dict(dividend=0,split=2)})

@pytest.mark.parametrize('symbol,side',[('SMH','SELL'),('QQQ','SELL'),('SPY','BUY')])
def test_forbidden_actions_never_mutate_balance(symbol,side):
    p=account();before=copy.deepcopy(p);order=dict(symbol=symbol,side=side,amount='100',quantity='1',decision_id='forbidden')
    with pytest.raises(ValueError):fill(p,order,dict(SMH=100,QQQ=100,TQQQ=100),DAY,dict(policy_hash=POLICY_HASH),observed_at=NOW)
    assert p==before

def test_margin_snapshot_rejected():
    from etf.dual.risk import validate
    s=snapshot(account(),dict(SMH=100,QQQ=100,TQQQ=100),DAY);s['margin_used']='1'
    with pytest.raises(ValueError,match='margin'):validate(dict(symbol='TQQQ',side='BUY',amount='100'),s,dict(policy_hash=POLICY_HASH))

def test_tqqq_exit_preserves_proceeds_and_gross_opportunity_cost():
    pa=pair();state=prepare(None,'2026-10-19',pa['decision']);p=state['accounts']['fusion'];p['cash']=8500;p['lots']['TQQQ']=[dict(quantity=10,cost_per_share=150,acquired='2026-10-15',settled_at='2026-10-16')]
    state=prepare(state,DAY,pa['decision']);q=qualified();q['symbols']['QQQ']['last']=100
    out=simulate(state,pa,q,observed_at=NOW);sales=[t for t in out['trades'] if t['model']=='fusion' and t['side']=='SELL']
    assert sales and sales[0]['reason']=='DUAL_INTRADAY_EXIT';p=out['state']['accounts']['fusion'];assert p['pending'] and quantity(p,'TQQQ')==0
    r=mark(p,dict(SMH=131.8,QQQ=100,TQQQ=120));assert r['risk_avoidance_gross_estimate']>0 and r['exit_opportunity_cost']<0
