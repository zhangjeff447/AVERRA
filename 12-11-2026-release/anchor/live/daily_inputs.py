"""Read completed official-market data for the frozen Anchor strategy."""
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
import json
from math import tanh
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import Request, build_opener, urlopen

import exchange_calendars
import pandas as pd

from paper_forward import ET, FROZEN_SHA, shares, timestamp
import l2r_sleeve as L2R
from strategy_b.policy import load_policy
from strategy_b.signals import signals

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
sys.path.insert(0, str(WORK / 'quant-minute-expansion-20261120'))
from fetch import NoRedirect, credentials

ALPACA = 'https://data.alpaca.markets/v2/stocks/bars'
CBOE = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/'
FRED = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id='
FRED_IDS = {'VIX': 'VIXCLS', 'VXN': 'VXNCLS'}
# 每年一份冻结名单（上一年最后一个交易日按 20 日成交额选前 100，方法见 work/anchor-annual-universe-20261128/build_roster.py）。
# 新年份名单生成后，由 add_roster.py 在这里加入其 SHA-256，并把 frozen-<年>-roster.json 放到同目录。
ROSTER_SHAS = {
    '2026': 'cf2f61b6416872e4ab46d0522486ad931be01460d54c51164b711cd9867b1a72',
}
ROSTER_SHA = ROSTER_SHAS['2026']
MAX_MISSING_AT_CUTOFF = 3   # 名单成员在截止日无成交的上限（并购/退市）；超过视为数据故障
SIGNALS_SHA = '33acafd80003fc6b05498acc39bdd4102e5ec8f4c8f4141b6dfadc59648acb9b'


def completed_bars(rows, symbols, sessions):
    """Reject duplicates, partial windows, and data stamped after the cutoff."""
    expected = set(sessions)
    result = {}
    for symbol in symbols:
        by_day = {}
        for row in rows.get(symbol, ()):
            day = timestamp(row['t']).astimezone(ET).date().isoformat()
            if day not in expected or day in by_day:
                raise ValueError('unexpected_daily_bar:' + symbol)
            if any(not shares(row[key]) for key in ('o', 'h', 'l', 'c', 'v')):
                raise ValueError('invalid_daily_bar:' + symbol)
            by_day[day] = row
        if by_day.keys() != expected:
            raise ValueError('completed_daily_history_missing:' + symbol)
        result[symbol] = by_day
    return result


def prior_volatility(text, prior):
    matches = [row['CLOSE'] for row in csv.DictReader(StringIO(text))
               if datetime.strptime(row['DATE'], '%m/%d/%Y').date().isoformat() == prior]
    if len(matches) != 1 or not shares(matches[0]):
        raise ValueError('prior_volatility_unavailable')
    return float(matches[0])


def fred_volatility(text, prior):
    rows = list(csv.reader(StringIO(text)))
    if not rows or len(rows[0]) != 2:
        raise ValueError('fred_volatility_format')
    matches = [value for day, value in rows[1:] if day == prior]
    if len(matches) != 1 or matches[0] in ('', '.') or not shares(matches[0]):
        raise ValueError('prior_volatility_unavailable')
    return float(matches[0])


def read_volatility(name, prior):
    """CBOE first (unchanged); FRED (which republishes the CBOE close) only if CBOE fails or lacks the prior close."""
    errors = {}
    for source, url, parse in (('cboe', CBOE + name + '_History.csv', prior_volatility),
                               ('fred', FRED + FRED_IDS[name], fred_volatility)):
        try:
            with urlopen(url, timeout=20) as response:
                data = response.read(2_000_001)
            if len(data) > 2_000_000:
                raise ValueError('volatility_response_too_large')
            return parse(data.decode(), prior), {source: sha256(data).hexdigest()}
        except (OSError, ValueError) as exc:
            errors[source] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    raise ValueError('prior_volatility_unavailable:' + name)


def volatility_state(prior):
    """用户 2026-11-29 批准：恐慌指数两个来源都取不到时，按"恐慌"处理（当天不新买量化），但不让整套系统停下，
    跌破 200 日线卖出、回撤暂停清仓、核心定投（本就不看恐慌指数）照常。"""
    volatility, hashes, unavailable = {}, {}, []
    for s in ('VIX', 'VXN'):
        try:
            volatility[s], hashes[s] = read_volatility(s, prior)
        except ValueError:
            volatility[s], hashes[s] = None, {'unavailable': True}
            unavailable.append(s)
    stress = bool(unavailable) or volatility['VIX'] >= 30 or volatility['VXN'] >= 35
    return volatility, hashes, stress, unavailable


def alpaca_pages(symbols, begin, end, *, adjustment, timeframe='1Day'):
    auth = credentials()
    headers = {'APCA-API-KEY-ID': auth['ALPACA_API_KEY'], 'APCA-API-SECRET-KEY': auth['ALPACA_API_SECRET']}
    params = dict(symbols=','.join(sorted(symbols)), start=begin.isoformat(), end=end.isoformat(),
                  timeframe=timeframe, feed='sip', adjustment=adjustment, sort='asc', limit=10000)
    rows, seen, digests = {}, set(), []
    for _ in range(12):
        url = ALPACA + '?' + urlencode(params)
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=20) as response:
            raw = response.read(8_000_001)
        if len(raw) > 8_000_000:
            raise ValueError('daily_response_too_large')
        page = json.loads(raw)
        digests.append(sha256(raw).hexdigest())
        if set(page['bars']) - set(symbols):
            raise ValueError('unexpected_price_symbol')
        for s, series in page['bars'].items():
            rows.setdefault(s, []).extend(series)
        token = page.get('next_page_token')
        if not token:
            return rows, digests
        if token in seen:
            raise ValueError('daily_pagination_loop')
        seen.add(token)
        params['page_token'] = token
    raise ValueError('daily_pagination_limit')


def roster_bars(rows, symbols, sessions):
    """Like completed_bars, but classify members instead of failing on two point-in-time cases:
    IPO_WARMUP: bars exist only for a contiguous tail ending at the cutoff (not enough history → ineligible,
    same as the research replica); NO_BARS_AT_CUTOFF: no bar on the cutoff and only a contiguous head before it
    (merged/delisted). Any other gap is still a data error."""
    result, status = {}, {}
    for symbol in symbols:
        by_day = {}
        for row in rows.get(symbol, ()):
            day = timestamp(row['t']).astimezone(ET).date().isoformat()
            if day not in sessions or day in by_day:
                raise ValueError('unexpected_daily_bar:' + symbol)
            if any(not shares(row[key]) for key in ('o', 'h', 'l', 'c', 'v')):
                raise ValueError('invalid_daily_bar:' + symbol)
            by_day[day] = row
        have = [d in by_day for d in sessions]
        if all(have):
            status[symbol] = 'COMPLETE'
        elif have[-1] and have.index(True) > 0 and all(have[have.index(True):]):
            status[symbol] = 'IPO_WARMUP'
        elif not have[-1] and (not any(have) or (have[0] and not any(have[have.index(False):]))):
            status[symbol] = 'NO_BARS_AT_CUTOFF'
        else:
            raise ValueError('completed_daily_history_missing:' + symbol)
        result[symbol] = by_day
    return result, status


def monthly_rollover(cutoff, year, cal):
    sha = ROSTER_SHAS.get(year)
    path = HERE/f'frozen-{year}-roster.json'
    if sha is None or not path.is_file():
        raise ValueError('new_annual_universe_required')
    roster_bytes = path.read_bytes()
    if sha256(roster_bytes).hexdigest() != sha:
        raise ValueError('frozen_roster_digest_changed')
    if sha256((HERE/'frozen_selection.py').read_bytes()).hexdigest() != SIGNALS_SHA:
        raise ValueError('frozen_signal_algorithm_changed')
    from frozen_selection import features, choose

    cohort = json.loads(roster_bytes)
    if cohort['year'] != year:
        raise ValueError('new_annual_universe_required')
    # Nasdaq documents the WBD cash merger and cessation of trading on 10-05.
    members = [m for m in cohort['selected'] if m['symbol'] != 'WBD' or cutoff <= '2026-10-05']
    names = [m['symbol'] for m in members]
    sessions = list(cal.sessions_window(cutoff, -253).strftime('%Y-%m-%d'))
    begin = datetime.fromisoformat(sessions[0]).replace(tzinfo=ET)
    end = datetime.fromisoformat(cutoff).replace(tzinfo=ET) + timedelta(days=1, seconds=-1)
    by_type, digests, statuses = {}, {}, {}
    for basis in ('raw','split'):
        bars, digests[basis] = alpaca_pages(names, begin, end, adjustment=basis)
        by_type[basis], statuses[basis] = roster_bars(bars, names, sessions)
    if statuses['raw'] != statuses['split']:
        raise ValueError('roster_raw_split_coverage_differs')
    excluded = {s: v for s, v in statuses['raw'].items() if v != 'COMPLETE'}
    if sum(v == 'NO_BARS_AT_CUTOFF' for v in excluded.values()) > MAX_MISSING_AT_CUTOFF:
        raise ValueError('too_many_roster_members_without_cutoff_bar')
    vectors=[]
    for member in members:
        s=member['symbol']
        if s in excluded:
            continue
        facts, reason = features({basis: rows[s] for basis, rows in by_type.items()},sessions,cutoff)
        if not facts and reason in ('PRICE_BELOW3','ADV_BELOW2M'):
            continue
        if not facts:
            raise ValueError('monthly_member_inputs_unverified:'+s+':'+str(reason))
        vectors.append(dict(member,features=facts))
    return dict(november_signal_asof=cutoff,selected=choose(vectors,'MOM5'),source_digests=digests,
                roster_year=year,roster_exclusions=excluded)


def r41_weights(bars, sessions, regime):
    """Frozen R41 candidate 1438. SMH is a fraction of the cash left after QQQ."""
    mode, base_smh = {'DEFENSIVE': (-1, .30), 'RECOVERY': (1, .50),
                      'RISK_ON': (.5, .70), 'STRONG_BULL': (-1, .90)}[regime]
    close = {s: pd.Series([float(bars[s][d]['c']) for d in sessions]) for s in ('QQQ', 'VOO', 'SMH')}
    relative = close['SMH'] / close['VOO']
    qqq = close['QQQ'] / close['VOO']
    strength = (.5 * tanh(8 * (relative.iloc[-1] / relative.iloc[-22] - 1))
                + .5 * tanh(5 * (relative.iloc[-1] / relative.iloc[-200:].mean() - 1)))
    vol = close['SMH'].pct_change().rolling(20).std().iloc[-252:]
    normal_vol = vol.median()
    if vol.isna().any() or not normal_vol > 0:
        raise ValueError('core_r41_volatility_unavailable')
    drawdown = 1 - close['SMH'].iloc[-1] / close['SMH'].iloc[-63:].max()
    risk = tanh(max(0., vol.iloc[-1] / normal_vol - 1)) * tanh(5 * drawdown)
    qqq_share = .20 + .10 * mode + .10 * tanh(8 * (qqq.iloc[-1] / qqq.iloc[-64] - 1))
    smh_share = base_smh + .225 + .30 * strength - .10 * risk
    return dict(known_through=sessions[-1], qqq_share=str(min(.60, max(.05, qqq_share))),
                smh_share=str(min(.95, max(.05, smh_share))))


def fetch_r41_weights(cal, prior, regime):
    sessions = cal.sessions_window(prior, -272).strftime('%Y-%m-%d').tolist()[-272:]
    if len(sessions) != 272 or sessions[-1] != prior:
        raise ValueError('core_r41_history_unavailable')
    begin = datetime.fromisoformat(sessions[0]).replace(tzinfo=ET)
    symbols = ('QQQ', 'VOO', 'SMH')
    rows, digests = alpaca_pages(symbols, begin, cal.session_close(prior).to_pydatetime(), adjustment='all')
    return r41_weights(completed_bars(rows, symbols, sessions), sessions, regime), digests


def fetch_inputs(day, monthly, now):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    cal = exchange_calendars.get_calendar('XNYS')
    if not cal.is_session(day) or day != now.astimezone(ET).date().isoformat():
        raise ValueError('wrong_day_for_live_facts')
    prior = cal.previous_session(day).date().isoformat()
    first = cal.sessions_in_range(day[:7]+'-01', day)[0].date().isoformat()
    cutoff = cal.previous_session(first).date().isoformat()
    if sha256((HERE/'anchor-policy-20261126.json').read_bytes()).hexdigest() != FROZEN_SHA:
        raise ValueError('strategy_manifest_changed')
    if monthly['november_signal_asof'] != cutoff:
        monthly = monthly_rollover(cutoff,day[:4],cal)
    basket = [row['symbol'] for row in monthly['selected']]
    if not basket or len(basket) != len(set(basket)):
        raise ValueError('invalid_frozen_monthly_basket')
    sessions = list(cal.sessions_window(prior, -260).strftime('%Y-%m-%d'))
    begin = datetime.fromisoformat(sessions[0]).replace(tzinfo=ET)
    end = datetime.fromisoformat(day).replace(tzinfo=ET) - timedelta(seconds=1)
    raw, raw_hash = alpaca_pages(['QQQ'], begin, end, adjustment='raw')
    split, split_hash = alpaca_pages(basket, begin, end, adjustment='split')
    qqq = completed_bars(raw, ['QQQ'], sessions)['QQQ']
    rows = completed_bars(split, basket, sessions)
    policy = load_policy()
    series = pd.Series({s: float(qqq[s]['c']) for s in sessions})
    states = signals(series, policy['market'])
    recovery_streak = 0
    for mark in reversed(tuple(states.values())):
        if not (mark.close > mark.ma200 and mark.ma50 > mark.ma200 and mark.ret20 > 0 and mark.vol20 < .35):
            break
        recovery_streak += 1
    volatility, hashes, stress, unavailable = volatility_state(prior)
    try:
        core_r41, core_hashes = fetch_r41_weights(cal, prior, states[prior].state)
    except (OSError, ValueError, KeyError, TypeError):
        core_r41, core_hashes = None, []
    extra = {}
    if L2R.ENABLED:
        # 2026-12-09 L2R: QQQ 前一交易日收盘 vs 200 日均线；算不出来就不给（core_plan 会等，不会乱买）。
        try:
            extra['l2r'] = L2R.signal(sessions, [qqq[s]['c'] for s in sessions])
        except (KeyError, ValueError, ArithmeticError):
            extra['l2r'] = None
    return dict(**extra, session=day, known_through=prior, strategy_sha256=FROZEN_SHA,
                fetched_at=datetime.now(timezone.utc).isoformat(), prior_state=states[prior].state,
                regime=states[prior].state, regimes_by_close={d: r.state for d,r in states.items()},
                stress=stress, volatility=volatility, volatility_unavailable=unavailable,
                recovery_streak=recovery_streak,
                core_r41=core_r41,
                basket=monthly['selected'], market={symbol: dict(previous_close=rows[symbol][prior]['c'],
                    ma200=sum(rows[symbol][day]['c'] for day in sessions[-200:])/200) for symbol in basket},
                daily_close={symbol: {s: row['c'] for s,row in series.items()} for symbol,series in rows.items()},
                source_digests=dict(qqq=raw_hash, stocks=split_hash, volatility=hashes, core_r41=core_hashes,
                                    monthly=monthly.get('source_digests')))


if __name__ == '__main__':
    now = datetime.now(ET)
    result=fetch_inputs(now.date().isoformat(), json.loads((HERE/'market-recheck-20261123.json').read_text()), now)
    with (HERE/f'daily-live-inputs-{result["session"]}.json').open('x') as output:
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps({k: result[k] for k in ('session','known_through','prior_state','stress','volatility')}))
