from datetime import datetime
from math import sin
import sqlite3

import exchange_calendars
import pytest

import daily_inputs
import live_service
from paper_forward import ET, FROZEN_SHA
from quant_plan import core_plan
from core_schedule import core_slot
from strategy_b.policy import load_policy


@pytest.mark.parametrize('regime,expected', [
    ('DEFENSIVE', (.10, .525)),
    ('RECOVERY', (.30, .725)),
    ('RISK_ON', (.25, .925)),
    ('STRONG_BULL', (.10, .95)),
])
def test_r41_reference_weights(regime, expected):
    sessions = list(range(272))
    bars = {symbol:{i:{'c':100 + sin(i/4)} for i in sessions} for symbol in ('QQQ','VOO','SMH')}
    marks = daily_inputs.r41_weights(bars, sessions, regime)
    assert marks['known_through'] == sessions[-1]
    assert (float(marks['qqq_share']), float(marks['smh_share'])) == pytest.approx(expected)
    bars['QQQ'][271]['c'] *= 1.05
    bars['SMH'][271]['c'] *= 1.05
    moved = daily_inputs.r41_weights(bars, sessions, regime)
    assert float(moved['qqq_share']) > float(marks['qqq_share'])
    if regime in ('DEFENSIVE', 'RECOVERY'):
        assert float(moved['smh_share']) > float(marks['smh_share'])


@pytest.mark.parametrize('cutoff', [None, '2026-12-02', '2026-12-03'])
def test_friday_plans_monday_batch_with_verified_r41_inputs(cutoff):
    at = datetime(2026, 12, 4, 15, 55, tzinfo=ET)
    assert core_slot(at).isoformat() == '2026-12-07'
    quotes = {s: dict(source='broker_mcp', is_realtime=True, is_stale=False, timestamp=at.isoformat(),
                      bid='99.90', ask='100.10', last='100') for s in ('QQQ','VOO','SMH')}
    books = dict(account_hash='test',as_of=at.isoformat(), cash_cents={'CORE':20025, 'QUANT':10000},
                 positions={'CORE':{'SMH':'1'}})
    broker = dict(account_hash='test',as_of=at.isoformat(),quotes=quotes,funds={'unleveraged':'200.25'})
    signals = dict(known_through=cutoff, qqq_share='.10', smh_share='.525') if cutoff else None
    frame = dict(known_through='2026-12-03',strategy_sha256=FROZEN_SHA,regime='DEFENSIVE',core_r41=signals)
    with sqlite3.connect(':memory:') as db:
        plan = core_plan(frame, books, broker, at, load_policy(), db)
        if cutoff != frame['known_through']:
            assert plan == {'reason':'WAIT_CORE_R41_INPUTS','decisions':[]}
            assert not db.execute("SELECT name FROM sqlite_master WHERE name='anchor_core_batches'").fetchone()
        else:
            amounts = {d['order']['symbol']:d['order']['budget_cents'] for d in plan['decisions']}
            assert amounts == {'QQQ': 1000, 'VOO': 4275, 'SMH': 4725}
            assert all(d['order']['side'] == 'BUY' for d in plan['decisions'])
            frame['core_r41']['qqq_share'] = '.2'
            assert core_plan(frame, books, broker, at, load_policy(), db)['decisions'] == plan['decisions']


@pytest.mark.parametrize('day, hour, expected', [(3, 21, 16), (27, 17, 13)])
def test_same_day_close_caps_request_at_exchange_close(monkeypatch, day, hour, expected):
    month = 12 if day == 3 else 11
    now = datetime(2026,month,day,hour,tzinfo=ET)
    session = now.date().isoformat()
    def bar(symbols, start, end, *, adjustment):
        assert end == datetime(2026,month,day,expected,tzinfo=ET)
        return {'ABBV':[dict(t=start.isoformat(),o=1,h=1,l=1,c=1,v=1)]}, []
    monkeypatch.setattr(live_service, 'alpaca_pages', bar)
    assert live_service.closing_marks(session, {'ABBV'}, now)['ABBV']['close'] == 1


def test_r41_daily_read_uses_272_completed_sessions(monkeypatch):
    cal = exchange_calendars.get_calendar('XNYS')
    prior = '2026-12-03'
    def bars(symbols, start, end, *, adjustment):
        assert adjustment == 'all' and end == cal.session_close(prior)
        sessions = cal.sessions_in_range(start.date().isoformat(), prior)
        assert len(sessions) == 272
        rows = [dict(t=day.to_pydatetime().replace(tzinfo=ET).isoformat(),o=1,h=1,l=1,c=100+sin(i/5),v=1)
                for i, day in enumerate(sessions)]
        return {s: rows for s in symbols}, ['verified-page']
    monkeypatch.setattr(daily_inputs, 'alpaca_pages', bars)
    weights, digests = daily_inputs.fetch_r41_weights(cal, prior, 'RECOVERY')
    assert weights['known_through'] == prior and digests == ['verified-page']
