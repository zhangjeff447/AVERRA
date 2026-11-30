from decimal import Decimal
import pytest

from core_schedule import allocate
from paper_forward import authorize_equity_side, CORE
from strategy_b.policy import load_policy
from test_native_order import BrokerFixture, NOW

@pytest.mark.parametrize('state,expected', [
    ('DEFENSIVE',(4000,1000)),('RECOVERY',(2500,2500)),
    ('RISK_ON',(1500,3500)),('STRONG_BULL',(500,4500)),
])
def test_split_by_state(state,expected):
    policy=load_policy()
    weights=policy['states'][state]['new_core_cash']
    books={'positions':{'CORE':{'QQQ':'100'}}}
    result=allocate(10000,weights,books,{},NOW,state=state,policy=policy,qqq_share='.50')
    assert result=={'QQQ':5000,'VOO':expected[0],'SMH':expected[1]}
    for cents in (0,99,101,9999):
        legacy=allocate(cents,weights,books,{},NOW,state=state,policy=policy,qqq_share='0')
        voo=int(cents*Decimal(weights['VOO']))
        assert legacy=={'VOO':voo,'SMH':cents-voo}

def test_core_floor_excludes_qqq_and_defensive_skips_smh():
    policy=load_policy()
    quotes={'VOO': BrokerFixture().snapshot['quotes']['CRWD']}
    for state,expected in [('RISK_ON',{'QQQ':5000,'VOO':0,'SMH':5000}),
                           ('DEFENSIVE',{'QQQ':5000,'VOO':4000,'SMH':1000})]:
        weights=policy['states'][state]['new_core_cash']
        books={'positions':{'CORE':{'VOO':'100','QQQ':'100000'}}}
        assert allocate(10000,weights,books,{'quotes':quotes},NOW,state=state,policy=policy,
                        qqq_share='.50')==expected

def test_qqq_is_core_buy_only():
    assert 'QQQ' in CORE
    authorize_equity_side('QQQ','BUY')
    with pytest.raises(ValueError):
        authorize_equity_side('QQQ','SELL')
