from datetime import timedelta

import pytest

from etf.broker import Broker, GuardedTransport
from etf.cycle import POLICY, account_symbols, action_key, authorize_order, plan
from etf.funds import normalize
from etf.reconciliation import validate_activation_positions
from etf.reference_planner import preview
from etf.runtime import cycle
from etf.telegram_reports import daily
import test_integration as fixtures


def signal(attack=True):
    return dict(fixtures.sig(attack), sma200='100')


def test_voo_buy_only_and_guarded_order_payload():
    assert POLICY['targets']=={'SMH':'0.42','VOO':'0.28','TQQQ':'0.30'}
    assert POLICY['core_targets']=={'SMH':'0.60','VOO':'0.40'}
    assert POLICY['defensive_targets']=={'SMH':'0.40','VOO':'0.60','TQQQ':'0.00'}
    broker=Broker(None,expected_account_hash='a'*64)
    params=broker.order_params(dict(id='test',symbol='VOO',side='BUY',amount='10.00'))
    assert params['symbol']=='VOO' and params['dollar_amount']=='10.00' and params['ref_id']=='test'
    for symbol,side in [('QQQ','BUY'),('QQQ','SELL'),('VOO','SELL'),('SPY','BUY'),('SMH','SELL')]:
        with pytest.raises(ValueError,match='order_policy_violation'):
            authorize_order(symbol,side)
    with pytest.raises(PermissionError,match='denied_before_transport'):
        GuardedTransport(None).call_tool('place_equity_order',params)


def test_attack_and_defensive_targets_with_equal_starting_positions():
    symbols=dict.fromkeys(account_symbols(),'0')
    s=dict(date=fixtures.DAY,quantities=symbols,prices=dict.fromkeys(symbols,'10'),
           net_assets='1000',settled_cash='1000',safe_cash='1000',settled_rotation='0',
           unsettled_sales='0',dividend_receivable='0',unresolved_orders=False,own_settled_cash_verified=True)
    def buy_amounts(snapshot,attack):
        orders=preview(snapshot,signal(attack),bps=0,core_symbol='VOO',allocation=POLICY)['orders']
        return {o['symbol']:o['amount'] for o in orders}
    assert buy_amounts(s,True)=={'SMH':'420.00','VOO':'280.00','TQQQ':'300.00'}
    assert buy_amounts(dict(s,settled_rotation='1000'),False)=={'SMH':'400.00','VOO':'600.00'}


def test_voo_enters_normal_cycle_and_is_not_duplicated_with_legacy_qqq(tmp_path):
    j=fixtures.journal(tmp_path)
    broker=fixtures.FakeBroker(cash='100',values=dict(SMH='600',VOO='0',TQQQ='300',QQQ='0'))
    read_only=cycle(j,broker,signal(),now=fixtures.NOW)
    assert (read_only['selected']['symbol'],read_only['selected']['amount'])==('VOO','99.75')
    assert broker.reviews==broker.submits==0
    broker.raw=fixtures.raw(cash='300',values=dict(SMH='300',VOO='0',TQQQ='300',QQQ='100'))
    s=normalize(broker.read(),now=fixtures.NOW)
    assert s['net_assets']=='1000' and s['values']['QQQ']=='100'
    smh_key=action_key(fixtures.DAY,dict(symbol='SMH',side='BUY',reason='ATTACK_CORE'))
    j.db.execute('INSERT INTO rf_actions VALUES(?,?)',(smh_key,'smh-used'))
    selected=plan(s,signal(),j,now=fixtures.NOW)['selected']
    assert (selected['symbol'],selected['amount'])==('VOO','179.85')
    key=action_key(fixtures.DAY,dict(symbol='QQQ',side='BUY',reason='ATTACK_CORE'))
    j.db.execute('INSERT INTO rf_actions VALUES(?,?)',(key,'old-qqq'))
    assert plan(s,signal(),j,now=fixtures.NOW)['selected'] is None


def test_voo_purchase_preserves_smh_filter_and_tqqq_exit(tmp_path):
    j=fixtures.journal(tmp_path)
    broker=fixtures.FakeBroker(cash='100',values=dict(SMH='600',VOO='0',TQQQ='300',QQQ='0'))
    breadth=dict(funds={'QQQ':dict(halve=True)},evidence_sha256='test')
    r=cycle(j,broker,signal(),now=fixtures.NOW,breadth=breadth)
    assert (r['selected']['symbol'],r['selected']['amount'])==('VOO','49.87')
    r=cycle(j,broker,signal(False),now=fixtures.NOW)
    assert (r['selected']['symbol'],r['selected']['side'],r['selected']['reason'])==('TQQQ','SELL','TREND_EXIT')


def test_manual_qqq_sale_and_voo_buy_reconcile_without_rewriting_baseline(tmp_path):
    j=fixtures.journal(tmp_path)
    baseline=dict(quantities=dict(SMH='10',QQQ='2',TQQQ='0'),orders=[],fills=[])
    j.save('rf_baseline',baseline)
    s=fixtures.raw(cash='100',values=dict(SMH='100',VOO='20',TQQQ='0',QQQ='0'))
    for symbol,side in [('QQQ','sell'),('VOO','buy')]:
        at=fixtures.NOW-timedelta(hours=1)
        s['orders'].append(dict(id=symbol,symbol=symbol,side=side,state='filled',created_at=at.isoformat(),
            placed_agent='user',agent_initiated=False,cumulative_quantity='2',
            executions=[dict(id=symbol+'-fill',price='10',quantity='2',fees='0',currency='USD',timestamp=at.isoformat())]))
    assert set(s['positions'])==set(account_symbols())
    validate_activation_positions(j,s)
    validate_activation_positions(j,s)
    assert j.load('rf_baseline')==baseline
    assert j.db.execute('SELECT count(*) FROM etf_intents').fetchone()[0]==0
    assert j.db.execute('SELECT count(*) FROM etf_audit WHERE event=?',('EXTERNAL_OR_MANUAL_ACTIVITY',)).fetchone()[0]==2
    report=daily(s,{},fixtures.NOW)
    assert 'VOO：2.000000 股' in report and 'QQQ：' not in report.replace('TQQQ：','')
    s['positions']['VOO']['quantity']='3'
    with pytest.raises(ValueError,match='position_history_unreconciled:VOO'):
        validate_activation_positions(j,s)
