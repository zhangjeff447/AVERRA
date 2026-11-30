"""年度名单：按年份加载、IPO 未满一年/并购退市不再让整套系统停下，其余数据缺口仍然报错。"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

import exchange_calendars
import pytest

import daily_inputs as di

ANNUAL = Path(__file__).resolve().parent / '_annual'
CAL = exchange_calendars.get_calendar('XNYS')
CUTOFF = '2026-12-31'


def bar(day, c, v=10_000_000):
    t = datetime.fromisoformat(day + 'T05:00:00+00:00')
    return dict(t=t.isoformat().replace('+00:00', 'Z'), o=c, h=c, l=c, c=c, v=v)


def sessions(n=253):
    return list(CAL.sessions_window(CUTOFF, -n).strftime('%Y-%m-%d'))


def test_roster_bars_classifies_point_in_time_cases():
    s = sessions(10)
    rows = {'FULL': [bar(d, 10) for d in s], 'IPO': [bar(d, 10) for d in s[4:]],
            'GONE': [bar(d, 10) for d in s[:6]], 'NONE': []}
    _, status = di.roster_bars(rows, list(rows), s)
    assert status == {'FULL': 'COMPLETE', 'IPO': 'IPO_WARMUP', 'GONE': 'NO_BARS_AT_CUTOFF', 'NONE': 'NO_BARS_AT_CUTOFF'}
    with pytest.raises(ValueError, match='completed_daily_history_missing:HOLE'):
        di.roster_bars({'HOLE': [bar(d, 10) for i, d in enumerate(s) if i != 5]}, ['HOLE'], s)
    with pytest.raises(ValueError, match='unexpected_daily_bar'):
        di.roster_bars({'X': [bar('2027-01-04', 10)]}, ['X'], s)


def roster(year, symbols):
    members = [dict(adv20=1e9 - i, cik=f'{i:010d}', figi=f'BBG{i:09d}', known_through=CUTOFF, symbol=s)
               for i, s in enumerate(symbols)]
    return json.dumps(dict(year=year, selection_cutoff=CUTOFF, selected=members), indent=2, sort_keys=True) + '\n'


@pytest.fixture
def fake_live(tmp_path, monkeypatch):
    shutil.copy(Path(di.__file__).with_name('frozen_selection.py'), tmp_path / 'frozen_selection.py')
    monkeypatch.setattr(di, 'HERE', tmp_path)
    s = sessions()
    def install(year, symbols, history):
        text = roster(year, symbols)
        (tmp_path / f'frozen-{year}-roster.json').write_text(text)
        monkeypatch.setitem(di.ROSTER_SHAS, year, sha256(text.encode()).hexdigest())
        def pages(names, begin, end, *, adjustment, timeframe='1Day'):
            return {n: history(n, s) for n in names}, ['digest-' + adjustment]
        monkeypatch.setattr(di, 'alpaca_pages', pages)
    return install, s


def rising(n, s, start=50.0, step=0.4):
    return [bar(d, start + step * i * (1 + (sum(map(ord, n)) % 5) / 10)) for i, d in enumerate(s)]


def test_new_year_roster_skips_ipo_and_merged_members(fake_live):
    install, s = fake_live
    def history(n, s):
        if n == 'NEWIPO': return rising(n, s[-120:])
        if n == 'BOUGHT': return rising(n, s[:200])
        return rising(n, s)
    install('2027', ['AAA', 'BBB', 'CCC', 'DDD', 'EEE', 'FFF', 'NEWIPO', 'BOUGHT'], history)
    out = di.monthly_rollover(CUTOFF, '2027', CAL)
    assert out['roster_exclusions'] == {'NEWIPO': 'IPO_WARMUP', 'BOUGHT': 'NO_BARS_AT_CUTOFF'}
    picked = [r['symbol'] for r in out['selected']]
    assert len(picked) == 5 and not {'NEWIPO', 'BOUGHT'} & set(picked)
    assert out['roster_year'] == '2027' and out['november_signal_asof'] == CUTOFF


def test_many_members_missing_is_still_a_data_failure(fake_live):
    install, s = fake_live
    install('2027', ['A1', 'A2', 'G1', 'G2', 'G3', 'G4'], lambda n, s: [] if n.startswith('G') else rising(n, s))
    with pytest.raises(ValueError, match='too_many_roster_members_without_cutoff_bar'):
        di.monthly_rollover(CUTOFF, '2027', CAL)


def test_missing_year_or_changed_file_stops(fake_live, tmp_path, monkeypatch):
    install, s = fake_live
    with pytest.raises(ValueError, match='new_annual_universe_required'):
        di.monthly_rollover(CUTOFF, '2028', CAL)
    install('2027', ['AAA'], lambda n, s: rising(n, s))
    (tmp_path / 'frozen-2027-roster.json').write_text(roster('2027', ['ZZZ']))
    with pytest.raises(ValueError, match='frozen_roster_digest_changed'):
        di.monthly_rollover(CUTOFF, '2027', CAL)


def test_2026_table_entry_is_the_live_file():
    live = Path(di.__file__).with_name('frozen-2026-roster.json')
    assert sha256(live.read_bytes()).hexdigest() == di.ROSTER_SHAS['2026'] == di.ROSTER_SHA


def test_validate_and_add_roster_tools():
    sys.path.insert(0, str(ANNUAL))
    import build_roster, add_roster
    live = Path(di.__file__).with_name('frozen-2026-roster.json').read_text()
    assert len(build_roster.validate_roster(live, '2026')['selected']) == 100
    d = json.loads(live)
    with pytest.raises(ValueError):
        build_roster.validate_roster(json.dumps(dict(d, year='2027'), indent=2, sort_keys=True) + '\n', '2027')
    swapped = dict(d, selected=[d['selected'][1], d['selected'][0]] + d['selected'][2:])
    with pytest.raises(ValueError, match='roster_not_ranked'):
        build_roster.validate_roster(json.dumps(swapped, indent=2, sort_keys=True) + '\n', '2026')
    source = Path(di.__file__).read_text()
    new = add_roster.add_year(source, '2027', 'a' * 64)
    assert "    '2027': '" + 'a' * 64 + "',\n}" in new and new.count('ROSTER_SHAS = {') == 1
    with pytest.raises(ValueError, match='year_already_present'):
        add_roster.add_year(new, '2027', 'b' * 64)


# ---------- 错误代码记录 ----------
def test_failure_details_keeps_internal_codes_only():
    from anchor_cycle import failure_details
    assert failure_details(ValueError('completed_daily_history_missing:WBD'))['reason'] == 'completed_daily_history_missing:WBD'
    assert failure_details(ValueError('prior_volatility_unavailable:VXN'))['reason'] == 'prior_volatility_unavailable:VXN'
    assert failure_details(ValueError('margin_in_use'))['reason'] == 'margin_in_use'
    for unsafe in ('{"detail": "token abc"}', 'Bad request from broker', 'a1b2c3d4e5f6a7b8c9d0', 'Traceback: x'):
        assert failure_details(ValueError(unsafe))['reason'] == 'ValueError'
    assert failure_details(KeyError('quantity'))['reason'] == 'KeyError'


# ---------- 恐慌指数备用来源 ----------
class Reply:
    def __init__(self, text): self.data = text.encode()
    def read(self, n): return self.data
    def __enter__(self): return self
    def __exit__(self, *a): return False


def fake_urlopen(table):
    def opener(url, timeout):
        for key, value in table.items():
            if key in url:
                if isinstance(value, Exception): raise value
                return Reply(value)
        raise AssertionError(url)
    return opener


def test_cboe_used_when_available(monkeypatch):
    monkeypatch.setattr(di, 'urlopen', fake_urlopen({'cboe': 'DATE,OPEN,HIGH,LOW,CLOSE\n11/25/2026,1,1,1,38.53\n',
                                                     'fred': AssertionError('FRED must not be called')}))
    value, digests = di.read_volatility('VXN', '2026-11-25')
    assert value == 38.53 and list(digests) == ['cboe']


def test_fred_fallback_when_cboe_fails_or_lags(monkeypatch):
    from urllib.error import URLError
    fred = 'observation_date,VXNCLS\n2026-11-24,36.42\n2026-11-25,38.53\n'
    monkeypatch.setattr(di, 'urlopen', fake_urlopen({'cboe': URLError('down'), 'fred': fred}))
    value, digests = di.read_volatility('VXN', '2026-11-25')
    assert value == 38.53 and list(digests) == ['fred']
    monkeypatch.setattr(di, 'urlopen', fake_urlopen({'cboe': 'DATE,OPEN,HIGH,LOW,CLOSE\n11/24/2026,1,1,1,36.42\n', 'fred': fred}))
    assert di.read_volatility('VXN', '2026-11-25')[0] == 38.53


def test_both_sources_missing_still_stops(monkeypatch):
    from urllib.error import URLError
    monkeypatch.setattr(di, 'urlopen', fake_urlopen({'cboe': URLError('down'), 'fred': 'observation_date,VIXCLS\n2026-11-25,.\n'}))
    with pytest.raises(ValueError, match='prior_volatility_unavailable:VIX'):
        di.read_volatility('VIX', '2026-11-25')
