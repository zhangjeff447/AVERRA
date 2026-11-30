"""EN1 shadow must reproduce the R23 backtest definition exactly and stay observation-only."""
from datetime import datetime, timedelta
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from en1_shadow import capture, en1


def reference(df):
    """R23 formulas (r23.py + trendlines.levels) on a one-symbol frame."""
    C, H, L = df.c, df.h, df.l
    clock = pd.Series(np.arange(len(C)), index=C.index)
    mean = C.rolling(20).mean(); mx = clock.rolling(20).mean(); vx = clock.rolling(20).var(ddof=0)
    cov = (C*clock).rolling(20).mean() - mean*mx
    center = mean + cov/vx*(19/2)
    atr = np.maximum(H - L, np.maximum((H - C.shift()).abs(), (L - C.shift()).abs())).rolling(14).mean()
    sup = L.shift().rolling(20).quantile(.1)
    ok = (C <= center) | (C - sup <= atr)
    return center.iloc[-1], sup.iloc[-1], atr.iloc[-1], bool(ok.iloc[-1])


@pytest.mark.parametrize('seed', range(25))
def test_matches_r23_backtest_definition(seed):
    rng = np.random.default_rng(seed)
    c = 100*np.cumprod(1 + rng.normal(0, .02, 40))
    o = c*(1 + rng.normal(0, .005, 40)); h = np.maximum(o, c)*(1 + abs(rng.normal(0, .01, 40))); l = np.minimum(o, c)*(1 - abs(rng.normal(0, .01, 40)))
    df = pd.DataFrame(dict(o=o, h=h, l=l, c=c))
    got = en1([dict(o=a, h=b, l=x, c=y) for a, b, x, y in zip(o, h, l, c)])
    center, sup, atr, ok = reference(df)
    assert got['center20'] == pytest.approx(center, abs=1e-3)
    assert got['support_zone'] == pytest.approx(sup, abs=1e-3)
    assert got['atr14'] == pytest.approx(atr, abs=1e-3)
    assert got['entry_ok_next_session'] is ok


def test_capture_writes_one_observation_after_close(tmp_path):
    import exchange_calendars
    from paper_forward import ET
    day = '2026-12-01'
    cal = exchange_calendars.get_calendar('XNYS')
    sessions = [s.date().isoformat() for s in cal.sessions_window(day, -40)]
    (tmp_path/'session-frame.json').write_text(json.dumps(dict(day=day, frame=dict(targets={'CRWD': '.1', 'MRK': '.2'}))))
    def fetch(symbols, begin, end, adjustment):
        assert end == cal.session_close(day).to_pydatetime() + __import__('datetime').timedelta(seconds=1)
        assert adjustment == 'split' and symbols == {'CRWD', 'MRK'}
        rows = {s: [dict(t=f'{d}T05:00:00Z', o=10+i, h=11+i, l=9+i, c=10.5+i, v=1) for i, d in enumerate(sessions)] for s in symbols}
        return rows, ['h']
    written = {}
    write = lambda path, value: written.__setitem__(path.name, value)
    before = datetime.fromisoformat(f'{day}T16:10:00').replace(tzinfo=ET)
    capture(tmp_path, before, write, fetch=fetch)
    assert written == {}
    after = datetime.fromisoformat(f'{day}T16:25:00').replace(tzinfo=ET)
    capture(tmp_path, after, write, fetch=fetch)
    out = written[f'en1-shadow-{day}.json']
    assert out['status'] == 'OBSERVED' and set(out['targets']) == {'CRWD', 'MRK'}
    assert out['targets']['CRWD']['close'] == 10.5 + 39


def test_missing_bars_are_reported_not_guessed(tmp_path):
    from paper_forward import ET
    day = '2026-12-01'
    (tmp_path/'session-frame.json').write_text(json.dumps(dict(day=day, frame=dict(targets={'CRWD': '.1'}))))
    written = {}
    capture(tmp_path, datetime.fromisoformat(f'{day}T16:25:00').replace(tzinfo=ET),
            lambda p, v: written.__setitem__(p.name, v), fetch=lambda *a, **k: ({}, []))
    assert written[f'en1-shadow-{day}.json']['status'] == 'PARTIAL'
    assert written[f'en1-shadow-{day}.json']['targets'] == {'CRWD': None}
