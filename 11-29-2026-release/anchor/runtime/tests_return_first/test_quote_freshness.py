from datetime import datetime,timezone,timedelta
import pytest
import qqq_mcp_adapter as adapter

NOW=datetime(2026,10,30,20,30,tzinfo=timezone.utc)
class Clock(datetime):
    @classmethod
    def now(cls,tz=None):return NOW if tz else NOW.replace(tzinfo=None)

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(adapter,'datetime',Clock)
    return object.__new__(adapter.MCPAdapter)

def payload():
    return dict(symbol='QQQ',last_trade_price='690.53',venue_last_trade_time='2026-10-30T19:59:59Z',
                last_non_reg_trade_price='692.74',venue_last_non_reg_trade_time='2026-10-30T20:29:59Z',
                bid_price='692.70',ask_price='692.80',venue_bid_time='2026-10-30T20:29:59Z',venue_ask_time='2026-10-30T20:29:59Z')

def test_newer_nonregular_trade_is_selected_with_matching_time(client):
    result=client._normalize_quote('QQQ',payload())
    assert result['last']==692.74 and result['price_session']=='non_regular'
    assert result['timestamp']=='2026-10-30T20:29:59+00:00'
    assert result['is_realtime'] and not result['is_stale']

def test_newer_regular_trade_wins(client):
    raw=payload();raw['venue_last_trade_time']='2026-10-30T20:30:00Z'
    result=client._normalize_quote('QQQ',raw)
    assert result['last']==690.53 and result['price_session']=='regular'

@pytest.mark.parametrize('value',[None,'invalid','2026-10-30T20:30:00'])
def test_missing_invalid_or_naive_trade_time_never_becomes_now(client,value):
    assert client._normalize_quote('QQQ',dict(last_trade_price='690.53',venue_last_trade_time=value)) is None

def test_stale_and_future_prices_are_not_realtime(client):
    raw=payload()
    for stamp in ['2026-10-30T20:20:00Z','2026-10-30T20:31:00Z']:
        raw['venue_last_trade_time']=stamp;raw['venue_last_non_reg_trade_time']=stamp
        result=client._normalize_quote('QQQ',raw)
        assert result['is_stale'] and not result['is_realtime']

def test_old_book_does_not_inherit_fresh_trade_timestamp(client):
    raw=payload();raw['venue_bid_time']='2026-10-30T20:20:00Z'
    result=client._normalize_quote('QQQ',raw)
    assert result['is_stale'] and not result['is_realtime']

def test_official_close_cannot_replace_live_quote(client):
    result=client._extract_quote_candidates(dict(data=dict(results=[dict(close=dict(symbol='QQQ',price='715.34',date='2026-10-29'),quote=payload())])))
    assert result['QQQ']['last_trade_price']=='690.53'
