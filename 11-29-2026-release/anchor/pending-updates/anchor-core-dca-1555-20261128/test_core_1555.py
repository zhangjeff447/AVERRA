"""每周两笔核心定投提前到前一个交易日收盘前 5 分钟（用户 2026-11-28 指定，R32）。"""
from datetime import date, datetime
import sqlite3
from unittest.mock import patch

import pytest

import core_schedule as c


def at(text):
    return datetime.fromisoformat(text)


@pytest.mark.parametrize('clock,target', [
    # 普通周：周一那笔在上周五 15:55，周五那笔在周四 15:55
    ('2026-12-04T15:55:00-05:00', date(2026, 12, 7)),
    ('2026-12-10T15:55:30-05:00', date(2026, 12, 11)),
    # 感恩节周：周五(半日市)那笔在周三 15:55
    ('2026-11-25T15:55:00-05:00', date(2026, 11, 27)),
    # 前一日是半日市：收盘 13:00，提前 5 分钟 = 12:55
    ('2026-11-27T12:55:00-05:00', date(2026, 11, 30)),
    ('2026-12-24T12:55:00-05:00', date(2026, 12, 28)),
    # 圣诞周：周四 12/24 那笔在周三 12/23 15:55
    ('2026-12-23T15:55:00-05:00', date(2026, 12, 24)),
    # 2024 耶稣受难日周（周四是第二笔）
    ('2024-03-27T15:55:59-04:00', date(2024, 3, 28)),
])
def test_slot_is_prior_session_five_minutes_before_close(clock, target):
    assert c.core_slot(at(clock)) == target
    assert c.core_window_open(at(clock))


@pytest.mark.parametrize('clock', [
    '2026-11-30T11:00:00-05:00',   # 旧时间不再买
    '2026-12-04T11:00:00-05:00',
    '2026-12-04T15:54:59-05:00',
    '2026-12-04T15:56:00-05:00',
    '2026-12-01T15:55:00-05:00',   # 次日周三不是定投日
    '2026-12-07T15:55:00-05:00',   # 次日周二不是定投日
    '2026-11-27T15:55:00-05:00',   # 半日市 13:00 已收盘
    '2026-11-26T15:55:00-05:00',   # 感恩节休市
    '2026-11-28T15:55:00-05:00',   # 周六
])
def test_other_minutes_closed(clock):
    assert c.core_slot(at(clock)) is None
    assert not c.core_window_open(at(clock))


def test_timezone_required():
    with pytest.raises(ValueError, match='timezone_required'):
        c.core_window_open(datetime(2026, 12, 4, 15, 55))


def run(db, books, clock):
    with patch.object(c, 'settled_order_cap', return_value=10**9), \
            patch.object(c, 'allocate', side_effect=lambda amount, *a, **kw: {'VOO': amount}):
        return c.core_batches(db, books, {}, at(clock), {'VOO': '0.8', 'SMH': '0.2'})


def test_week_budget_split_and_restart_safe():
    db = sqlite3.connect(':memory:')
    books = {'cash_cents': {'CORE': 10025}, 'core_dividend_cents': 0}
    first = run(db, books, '2026-12-04T15:55:00-05:00')
    assert first == {'WEEKLY': {'VOO': 5000}}
    assert run(db, books, '2026-12-04T15:55:40-05:00') == first   # 同一分钟重启不重复
    assert db.execute('SELECT * FROM anchor_core_weeks').fetchall() == [('2026-12-07', 10000)]
    books['cash_cents']['CORE'] = 5025 + 7000                        # 周中新入金留到下周
    assert run(db, books, '2026-12-10T15:55:00-05:00') == {'WEEKLY': {'VOO': 5000}}
    assert run(db, books, '2026-12-11T11:00:00-05:00') == {}
    books['cash_cents']['CORE'] = 7025
    assert run(db, books, '2026-12-11T15:55:00-05:00') == {'WEEKLY': {'VOO': 3500}}
    assert db.execute('SELECT * FROM anchor_core_weeks ORDER BY 1').fetchall() == [
        ('2026-12-07', 10000), ('2026-12-14', 7000)]
    ids = [r[0] for r in db.execute('SELECT id FROM anchor_core_batches ORDER BY 1')]
    assert ids == ['2026-12-04T15:55:WEEKLY', '2026-12-10T15:55:WEEKLY', '2026-12-11T15:55:WEEKLY']


def test_transition_after_monday_eleven_oclock_buy():
    """周一 11/30 旧代码 11:00 已买前半；周一收盘后安装，周四 15:55 只买后半。"""
    db = sqlite3.connect(':memory:')
    books = {'cash_cents': {'CORE': 10025}, 'core_dividend_cents': 0}
    db.execute('CREATE TABLE anchor_core_weeks (first_day TEXT PRIMARY KEY, budget INTEGER NOT NULL)')
    db.execute("INSERT INTO anchor_core_weeks VALUES ('2026-11-30', 20001)")
    db.commit()
    assert run(db, books, '2026-12-03T15:55:00-05:00') == {'WEEKLY': {'VOO': 10000}}
    books['cash_cents']['CORE'] = 25 + 10001
    assert run(db, books, '2026-12-03T15:55:00-05:00') == {'WEEKLY': {'VOO': 10000}}


def test_half_day_slot_buys_next_monday():
    db = sqlite3.connect(':memory:')
    books = {'cash_cents': {'CORE': 2025}, 'core_dividend_cents': 0}
    assert run(db, books, '2026-11-27T12:55:00-05:00') == {'WEEKLY': {'VOO': 1000}}
    assert db.execute('SELECT * FROM anchor_core_weeks').fetchall() == [('2026-11-30', 2000)]


def test_dividend_pool_unchanged_outside_slot():
    db = sqlite3.connect(':memory:')
    books = {'cash_cents': {'CORE': 3025}, 'core_dividend_cents': 3000}
    assert run(db, books, '2026-12-02T13:00:00-05:00') == {'DIVIDEND': {'VOO': 3000}}
