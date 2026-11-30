"""订单只读最近 120 天：按新到旧分页，读到窗口外就停；顺序异常时退回读全部（旧行为）。"""
from datetime import datetime, timedelta, timezone
import inspect

import pytest

import anchor_broker
from anchor_broker import AnchorBroker, RECENT_ORDER_DAYS

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)


def order(days_ago, i=0):
    t = NOW - timedelta(days=days_ago, seconds=i)
    return dict(id=f'o{days_ago}-{i}', created_at=t.isoformat().replace('+00:00', 'Z'), state='filled')


class Fake(AnchorBroker):
    def __init__(self, pages):
        self.pages = pages; self.calls = 0; self.account = 'acct'

    def call(self, name, params):
        n = 0 if 'cursor' not in params else int(params['cursor'])
        self.calls += 1
        nxt = str(n + 1) if n + 1 < len(self.pages) else None
        return {'data': {'orders': self.pages[n], 'next': nxt}}


def test_stops_after_page_that_reaches_window_edge():
    pages = [[order(1), order(5)], [order(60), order(130)], [order(200), order(300)], [order(400)]]
    b = Fake(pages)
    rows = b.recent_collection('get_equity_orders', 'orders', now=NOW)
    assert b.calls == 2 and [r['id'] for r in rows] == ['o1-0', 'o5-0', 'o60-0', 'o130-0']


def test_reads_everything_when_window_not_reached_or_last_page():
    b = Fake([[order(1)], [order(30)], [order(90)]])
    assert len(b.recent_collection('get_option_orders', 'orders', now=NOW)) == 3 and b.calls == 3


def test_falls_back_to_full_read_if_not_newest_first():
    b = Fake([[order(5), order(10)], [order(2), order(130)], [order(300)]])   # 第二页比第一页新：顺序不可信
    assert len(b.recent_collection('get_equity_orders', 'orders', now=NOW)) == 5 and b.calls == 3
    b = Fake([[order(130), order(5)], [order(300)]])                       # 页内乱序
    assert len(b.recent_collection('get_equity_orders', 'orders', now=NOW)) == 3 and b.calls == 2
    b = Fake([[{'id': 'x'}], [order(300)]])                                # 缺 created_at
    assert len(b.recent_collection('get_equity_orders', 'orders', now=NOW)) == 2 and b.calls == 2


def test_window_covers_gtc_lifetime_and_bad_payload_still_fails():
    assert RECENT_ORDER_DAYS > 90
    class Bad(Fake):
        def call(self, name, params): return {'data': {'orders': None}}
    with pytest.raises(ValueError, match='collection_incomplete'):
        Bad([]).recent_collection('get_equity_orders', 'orders', now=NOW)


def test_live_paths_use_recent_reads():
    src = inspect.getsource(AnchorBroker._read_anchor)
    assert "self.recent_collection('get_equity_orders', 'orders')" in src
    assert "self.recent_collection('get_option_orders', 'orders')" in src
    import native_notifications, live_service
    assert "getattr(broker, 'recent_collection', broker.collection)" in inspect.getsource(native_notifications.poll_manual_fills)
    assert 'timedelta(days=7)' in inspect.getsource(live_service.manual_notification_check)
