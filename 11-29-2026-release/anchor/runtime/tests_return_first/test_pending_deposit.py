"""Pending deposits are a normal WAIT; the own-funds gate stays closed."""
import pytest
import test_integration as fixture
from test_integration import FakeBroker,journal,sig
from etf.runtime import cycle
from etf.funds import normalize
from etf.telegram_reports import decision


def test_pending_deposit_waits_without_review_or_submit(tmp_path):
    j=journal(tmp_path);b=FakeBroker(cash='0.43')
    b.raw['funds']['pending_external_credits']='100'
    result=cycle(j,b,sig(),live=True,now=fixture.NOW)
    assert result['reason']=='WAIT_PENDING_DEPOSIT'
    assert result['phase']=='ATTACK' and result['signal_date']==sig()['date']
    assert result['selected'] is None and result['executions']==[]
    assert result['reported_cash']=='0.43' and result['pending_external_credits']=='100'
    assert 'safe_cash' not in result and result['cash_basis']=='UNVERIFIED_PENDING_DEPOSIT'
    assert b.reviews==b.submits==0 and not j.active()
    assert j.db.execute('SELECT COUNT(*) FROM etf_intents').fetchone()[0]==0
    text=decision(result)
    assert '待到账入金：$100.00' in text and '账户现金：$0.43' in text
    assert '等待入金结算' in text and 'ValueError' not in text
    assert '可用自有资金：待核实' in text
    # The same account is evaluated normally after broker-confirmed settlement.
    b.raw['funds']['pending_external_credits']='0'
    settled=cycle(j,b,sig(),live=False,now=fixture.NOW)
    assert settled['reason']!='WAIT_PENDING_DEPOSIT' and settled['safe_cash']=='0.18'
    assert b.reviews==b.submits==0


def test_pending_deposit_does_not_weaken_normalize_or_mask_other_failures(tmp_path):
    j=journal(tmp_path);b=FakeBroker()
    b.raw['funds']['pending_external_credits']='100'
    with pytest.raises(ValueError,match='pending_external_credit_wait'):
        normalize(b.read())
    b.raw['orders']=[dict(state='queued',id='open',symbol='QQQ',side='buy')]
    with pytest.raises(ValueError):cycle(j,b,sig(),live=False,now=fixture.NOW)
    assert b.reviews==b.submits==0
