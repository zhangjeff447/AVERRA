from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

from etf.broker import GuardedTransport
from etf.cycle import plan
from etf.journal import Journal
from etf.runtime import cycle
from etf.service_reports import target_weights_line
from etf.telegram_reports import decision_notification
from test_integration import raw as broker_snapshot


NOW = datetime(2026,10,16,14,5,tzinfo=timezone.utc)
SIGNAL = dict(date='2026-10-15', strategy_b=dict(day='2026-10-15',state='RISK_ON',close=600.0,
              ma50=580.0,ma200=550.0,ret20=.04,vol20=.2,below_ma50=0))


def snapshot(cash='100', voo='20', smh='80'):
    return dict(safe_cash=cash,net_assets=str(D(voo)+D(smh)+D(cash)),account_hash='a'*64,
                quantities=dict(VOO=voo,SMH=smh,TQQQ='0',QQQ='0'),
                quotes={s:dict(last='1',ask='1') for s in ('VOO','SMH','TQQQ','QQQ')})


def test_shared_envelope_is_anchored_across_fills_and_approval_rechecks():
    j=Journal(':memory:')
    j.bind_account('a'*64)
    first=plan(snapshot(),SIGNAL,j,now=NOW,persist_allocation=True)
    assert first['core_allocation']=={'VOO':'30.00','SMH':'70.00'}
    initial=first['selected']
    row=j.reserve(initial['decision_id'],initial,snapshot(),now=NOW)
    assert plan(snapshot(),SIGNAL,j,now=NOW,exclude_intent=row['id'])['selected']==initial
    after=plan(snapshot(cash='62',voo='50'),SIGNAL,j,now=NOW)['selected']
    assert (after['symbol'],after['amount'])==('SMH','62.00')
    with pytest.raises(ValueError,match='one_unresolved_intent'):
        j.reserve(after['decision_id'],after,snapshot(cash='62',voo='50'),now=NOW)


def test_core_floor_redirects_cash_and_below_minimum_waits():
    j=Journal(':memory:')
    assert plan(snapshot(cash='10',voo='5',smh='95'),SIGNAL,j,now=NOW)['core_allocation']=={'VOO':'10.00','SMH':'0.00'}
    assert plan(snapshot(cash='0.99'),SIGNAL,j,now=NOW)['reason']=='WAIT_STRATEGY_B_CASH'
    assert j.load('strategy_b_core_allocation:2026-10-16') is None
    stale=dict(SIGNAL, date='2026-10-14',strategy_b=dict(SIGNAL['strategy_b'],day='2026-10-14'))
    with pytest.raises(ValueError,match='signal_session_stale'):
        plan(snapshot(),stale,j,now=NOW)


@pytest.mark.parametrize(('symbol','side'), [('VOO','sell'),('SMH','sell'),('TQQQ','buy'),('TQQQ','sell'),('QQQ','buy')])
@pytest.mark.parametrize('tool', ['review_equity_order','place_equity_order'])
def test_disallowed_orders_are_denied_before_transport(symbol,side,tool):
    guarded=GuardedTransport(None,live=True)
    with pytest.raises(ValueError,match='order_policy_violation'):
        guarded.call_tool(tool,dict(symbol=symbol,side=side))
    assert guarded.calls==[]


def test_readonly_cycle_and_notifications():
    raw=broker_snapshot(values=dict(VOO='200',SMH='800',TQQQ='0',QQQ='0'),cash='100')
    class ReadOnlyBroker:
        def read(self): return raw
    j=Journal(':memory:')
    result=cycle(j,ReadOnlyBroker(),SIGNAL,now=NOW,live=False)
    assert result['strategy_b_state']=='RISK_ON' and result['selected']['symbol']=='VOO'
    assert j.active()==[]
    report=target_weights_line(result)
    assert 'VOO 20% · SMH 80%' in report and 'VOO 30% · SMH 70%' in report and 'TQQQ｜目标 0%' in report
    text=decision_notification(result,Path('/nonexistent'),NOW)
    assert '当前模式｜进攻' in text and '纠偏后本日计划' in text and '固定价格止损未启用' not in text


def test_pending_credit_blocks_without_changing_market_state():
    raw=broker_snapshot(values=dict(VOO='200',SMH='800',TQQQ='0',QQQ='0'),cash='100')
    raw['funds']['pending_external_credits']='100'
    class PendingBroker:
        def read(self): return raw
    result=cycle(Journal(':memory:'),PendingBroker(),SIGNAL,now=NOW,live=False)
    assert result['strategy_b_state']=='RISK_ON' and result['selected'] is None
    assert result['reason']=='WAIT_PENDING_DEPOSIT'
