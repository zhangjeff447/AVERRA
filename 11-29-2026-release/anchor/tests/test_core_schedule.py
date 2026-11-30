from datetime import date, datetime
import pytest
from core_schedule import weekly_sessions, core_window_open


def test_regular_week_and_holidays():
    assert weekly_sessions(date(2024, 1, 8)) == (date(2024, 1, 8), date(2024, 1, 12))
    assert weekly_sessions(date(2024, 1, 15)) == (date(2024, 1, 16), date(2024, 1, 19))
    assert weekly_sessions(date(2024, 3, 29)) == (date(2024, 3, 25), date(2024, 3, 28))


def test_only_exact_window_and_aware_timezone():
    assert core_window_open(datetime.fromisoformat('2024-03-28T11:00:59-04:00'))
    assert not core_window_open(datetime.fromisoformat('2024-03-28T10:59:59-04:00'))
    assert not core_window_open(datetime.fromisoformat('2024-03-27T11:00:00-04:00'))
    with pytest.raises(ValueError, match='timezone_required'):
        core_window_open(datetime(2024, 3, 28, 11))
