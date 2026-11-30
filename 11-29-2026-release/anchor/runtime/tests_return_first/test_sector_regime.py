import hashlib
import json

import pandas as pd
import pytest

from etf.cycle import POLICY, defense_reason
from etf.runtime import cycle
from etf.sector_regime import history, latest
from etf.telegram_reports import decision_notification
import test_integration as fixtures


def closes(smh,voo=None):
    count=len(smh)
    return pd.DataFrame(dict(SMH=smh,VOO=voo or [100]*count,QQQ=list(range(100,100+count))))


def test_sector_entry_confirmation_and_price_recovery_are_causal():
    data=closes([100]*205+[90]*3+[101]*5)
    states=history(data)['smh_bear']
    assert states.iloc[205:].tolist()==[False,False,True,True,True,True,True,False]
    for end in range(205,len(data)+1):
        assert latest(data.iloc[:end])['smh_bear']==states.iloc[end-1]


def test_absolute_weakness_alone_is_not_semiconductor_bear():
    data=closes([100]*205+[90]*6,[100]*205+[80]*6)
    state=latest(data)
    assert not state['smh_bear']
    assert state['smh_distance_pct']<0<state['smh_relative_63_pct']
    assert state['broad_view']=='DIVERGENT'


def test_sector_defense_uses_existing_full_exit_without_review_or_submit(tmp_path):
    journal=fixtures.journal(tmp_path)
    broker=fixtures.FakeBroker(cash='100',values=dict(SMH='500',VOO='100',TQQQ='300',QQQ='0'))
    signal=dict(fixtures.sig(),sma200='100',sector_regime=latest(closes([100]*205+[90]*3)))
    r=cycle(journal,broker,signal,now=fixtures.NOW)
    assert r['phase']=='DEFENSIVE' and r['defense_reason']=='SMH_SECTOR_BEAR'
    assert (r['selected']['symbol'],r['selected']['side'],r['selected']['quantity'])==('TQQQ','SELL','30.000000')
    assert r['selected']['reason']=='TREND_EXIT'
    assert broker.reviews==broker.submits==0
    text=decision_notification(r,tmp_path,fixtures.NOW)
    assert '当前模式｜防御 · 半导体熊市' in text.partition('\n\n详情')[0]
    assert '63日相对 VOO' in text


def test_legacy_qqq_defense_still_applies_and_missing_sector_evidence_fails_closed():
    signal=dict(fixtures.sig(False),sma200='100',sector_regime=dict(smh_bear=False))
    assert defense_reason(signal,use_sector=True)=='QQQ_TREND_DEFENSE'
    with pytest.raises(ValueError,match='sector_regime_unverified'):
        defense_reason(dict(signal,sector_regime=None),use_sector=True)


def test_same_day_cutover_keeps_existing_qqq_fingerprint(tmp_path):
    journal=fixtures.journal(tmp_path)
    broker=fixtures.FakeBroker(cash='0.30',values=dict(SMH='100',VOO='0',TQQQ='0',QQQ='0'))
    signal=dict(fixtures.sig(),sma200='100')
    sector=latest(closes([100]*205+[90]*3))
    initial=hashlib.sha256(json.dumps(signal,sort_keys=True).encode()).hexdigest()
    suffix=POLICY['version']+':'+fixtures.DAY
    journal.save('rf_signal:'+suffix,initial)
    new=dict(signal,sector_regime=sector)
    assert cycle(journal,broker,new,live=True,now=fixtures.NOW)['phase']=='DEFENSIVE'
    assert journal.load('rf_signal:'+suffix)==initial
    assert journal.load('rf_sector_signal:'+suffix)
    with pytest.raises(ValueError,match='completed_daily_signal_changed'):
        cycle(journal,broker,dict(new,sector_regime=dict(sector,smh_bear=False)),now=fixtures.NOW)
    with pytest.raises(ValueError,match='completed_daily_signal_changed'):
        cycle(journal,broker,dict(new,sma50='120'),now=fixtures.NOW)
    assert broker.reviews==broker.submits==0


def test_pending_approval_reports_defense_separately_from_wait(tmp_path):
    journal=fixtures.journal(tmp_path)
    broker=fixtures.FakeBroker(cash='100',values=dict(SMH='500',VOO='100',TQQQ='300',QQQ='0'))
    broker.raw['pending_approvals']=[{'id':'fixture'}]
    signal=dict(fixtures.sig(),sma200='100',sector_regime=latest(closes([100]*205+[90]*3)))
    result=cycle(journal,broker,signal,now=fixtures.NOW)
    body=decision_notification(result,tmp_path,fixtures.NOW)
    assert 'WAIT · 请在 Robinhood 查看审批' in body
    assert '当前模式｜防御 · 半导体熊市' in body
    assert broker.reviews==broker.submits==0


def test_holdings_report_distinguishes_broker_weights_from_mode_targets(tmp_path):
    from etf.service_reports import holdings_report

    journal=fixtures.journal(tmp_path)
    raw=fixtures.raw(cash='0',values=dict(SMH='800',VOO='200',TQQQ='0',QQQ='0'))
    bear=latest(closes([100]*205+[90]*3))
    for phase,sector,expected in (
        ('DEFENSIVE',bear,'VOO 60% · SMH 40% · TQQQ 0%'),
        ('ATTACK',dict(bear,smh_bear=False),'VOO 28% · SMH 42% · TQQQ 30%'),
        ('ATTACK',None,'模式待核实'),
    ):
        result=dict(phase=phase,sector_regime=sector)
        report=holdings_report(journal,raw,result,fixtures.NOW)
        assert '实际持仓｜VOO 20% · SMH 80% · TQQQ 0%' in report
        assert '当前目标｜'+expected in report
