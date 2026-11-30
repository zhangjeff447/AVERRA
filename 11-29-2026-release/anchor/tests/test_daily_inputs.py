from datetime import timedelta

import exchange_calendars
import pytest

from anchor_cycle import cycle
from daily_inputs import completed_bars, prior_volatility
from risk_checkpoint import record_close
from ledger_rollforward import rollforward
from monthly_sweep import record_sweep
from session_frame import opening_marks, verify_opening
from test_paper_forward import NOW


def test_rollover_history_rejects_missing_and_newer_sessions():
    bar = dict(t='2026-11-20T05:00:00+00:00', o=10,h=11,l=9,c=10,v=10)
    assert completed_bars({'QQQ':[bar]},['QQQ'],['2026-11-20'])['QQQ']['2026-11-20'] == bar
    with pytest.raises(ValueError,match='completed_daily_history_missing'):
        completed_bars({'QQQ':[bar]},['QQQ'],['2026-11-19','2026-11-20'])
    with pytest.raises(ValueError,match='unexpected_daily_bar'):
        completed_bars({'QQQ':[dict(bar,t='2026-11-23T05:00:00+00:00')]},['QQQ'],['2026-11-20'])
    assert prior_volatility('DATE,CLOSE\n11/20/2026,45.25\n11/23/2026,20\n','2026-11-20')==45.25


def test_only_completed_non_interpolated_open_can_trigger_delay_and_must_cross_check():
    cal=exchange_calendars.get_calendar('XNYS')
    opened=cal.session_open('2026-11-23').to_pydatetime()
    bars=[dict(begins_at=(opened+timedelta(minutes=i)).isoformat(),session='reg',volume=50,open_price='100')
          for i in (0,1)]
    raw={'data':{'results':[dict(symbol='CRWD',bounds='regular',interval='minute',bars=bars)]}}
    first=opening_marks(raw,['CRWD'],opened,opened+timedelta(seconds=75))
    assert first['CRWD']['delay_confirmed'] is False
    confirmed=opening_marks(raw,['CRWD'],opened,opened+timedelta(minutes=2))
    assert confirmed['CRWD']['delay_confirmed'] is True
    day='2026-11-23'
    assert verify_opening(confirmed,{'CRWD':[{'t':opened.isoformat(),'o':'120'}]},day)=={}
    assert verify_opening(confirmed,{'CRWD':[{'t':opened.isoformat(),'o':'100'}]},day)['CRWD']['official_open']=='100'


def test_risk_checkpoint_is_only_published_after_close_and_survives_restart(tmp_path):
    day='2026-11-23'
    now=NOW.replace(hour=16,minute=2)
    path=tmp_path/'risk.sqlite'
    old=dict(valued_through='2026-11-20',prior_nav_cents=10000,unit='1',cycle_peak='1',paused=False)
    valuation=dict(price_session=day,nav_cents=9000,deposit_cents=0,transfer_out_cents=0)
    with pytest.raises(ValueError,match='only_completed_session'):
        record_close(path, day, valuation=valuation, previous=old, now=NOW)
    state=record_close(path,day,valuation=valuation,previous=old,now=now)
    assert state['paused'] and state['pause_day']==day
    assert record_close(path,day,valuation=valuation,previous=old,now=now)==state
    with pytest.raises(ValueError,match='conflicting_completed'):
        record_close(path,day,valuation=dict(valuation,nav_cents=11000),previous=old,now=now)


def test_second_executor_does_not_contact_broker(tmp_path):
    import fcntl

    path=tmp_path/'plan.sqlite'
    with path.with_suffix('.executor.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert cycle(path,None,None,None,None)=={'status':'WAIT_EXECUTOR_BUSY'}


def test_frozen_monthly_transfer_holds_cash_until_next_open_and_is_idempotent(tmp_path):
    import sqlite3
    from datetime import datetime

    path = tmp_path/'cash.sqlite'
    start = datetime.fromisoformat('2026-11-30T09:31:00-05:00')
    close = datetime.fromisoformat('2026-12-01T16:05:00-05:00')
    release = datetime.fromisoformat('2026-12-02T09:31:00-05:00')
    opening=dict(account_hash='fixture',opening_snapshot=dict(asof=start.isoformat(),books={
        'CORE':{'cash_cents':25,'positions':{}}, 'QUANT':{'cash_cents':50000,'positions':{}},
    }))
    events=[dict(id='mcp-1',kind='DEPOSIT',source='broker',status='completed',net_amount='100',
                 received_at='2026-12-01T10:06:00-05:00')]
    with sqlite3.connect(path) as db:
        books=rollforward(db,opening,close,cash_events=events,regimes={'2026-11-30':'STRONG_BULL'})
        assert record_sweep(path,events,books,regime='STRONG_BULL',opening_at=start,at=close,t0_used_cents=0)==5000
        assert record_sweep(path,events,books,regime='STRONG_BULL',opening_at=start,at=close,t0_used_cents=0)==5000
        before=rollforward(db,opening,close,cash_events=events,regimes={'2026-11-30':'STRONG_BULL'})
        after=rollforward(db,opening,release,cash_events=events,regimes={'2026-11-30':'STRONG_BULL'})
    assert before['cash_cents']=={'CORE':10025,'QUANT':45000} and before['in_transit_cents']==5000
    assert after['cash_cents']=={'CORE':15025,'QUANT':45000} and after['in_transit_cents']==0
def test_sip_tiebreak_uses_the_actual_open_and_keeps_conflict_for_gap_filter():
    from datetime import datetime, timedelta
    from decimal import Decimal
    from session_frame import verify_sip_opening

    opened = datetime.fromisoformat('2026-11-24T09:30:00-05:00')
    marks = {'CRWD':{'open_proxy':'210.53','open_session':'2026-11-24','delay_confirmed':True}}
    moomoo = {'CRWD':Decimal('211.99')}
    bar = {'t':opened.isoformat(),'o':'211.99','v':100}
    matched = verify_sip_opening(marks,moomoo,{'CRWD':[bar]},opened,opened+timedelta(minutes=1))
    assert matched['CRWD']['confirmation'] == 'SIP_AND_MOOMOO_FIRST_MINUTE'
    assert matched['CRWD']['opening_price_checks'] == ['210.53','211.99']
    for invalid in (dict(bar,o='220'),dict(bar,v=0),dict(bar,t=(opened+timedelta(minutes=1)).isoformat())):
        assert verify_sip_opening(marks,moomoo,{'CRWD':[invalid]},opened,opened+timedelta(minutes=2)) == {}
