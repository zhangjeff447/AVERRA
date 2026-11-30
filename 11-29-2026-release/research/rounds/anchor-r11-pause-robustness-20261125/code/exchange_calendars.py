"""离线替身：XNYS 交易日取自 data/QQQ.csv 的日期（QQQ 在每个 NYSE 交易日交易）。只实现 replay 用到的方法。"""
import csv
from pathlib import Path
import pandas as pd

_DAYS = None
def _days():
    global _DAYS
    if _DAYS is None:
        with open(Path(__file__).resolve().parent/'data'/'QQQ.csv') as f:
            _DAYS = pd.DatetimeIndex(sorted({r['Date'] for r in csv.DictReader(f)}))
    return _DAYS

class _Cal:
    def sessions_in_range(self, start, end):
        d = _days(); return d[(d >= pd.Timestamp(start)) & (d <= pd.Timestamp(end))]
    def previous_session(self, day):
        d = _days(); i = d.searchsorted(pd.Timestamp(day)); return d[i-1]
    def next_session(self, day):
        d = _days(); i = d.searchsorted(pd.Timestamp(day), side='right'); return d[i]
    def is_session(self, day):
        return pd.Timestamp(day) in _days()

def get_calendar(name):
    assert name == 'XNYS'
    return _Cal()
