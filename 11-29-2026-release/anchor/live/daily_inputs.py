"""Read completed official-market data for the frozen Anchor strategy."""
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import Request, build_opener, urlopen

import exchange_calendars
import pandas as pd

from paper_forward import ET, FROZEN_SHA, shares, timestamp
from strategy_b.policy import load_policy
from strategy_b.signals import signals

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
sys.path.insert(0, str(WORK / 'quant-minute-expansion-20261120'))
from fetch import NoRedirect, credentials

ALPACA = 'https://data.alpaca.markets/v2/stocks/bars'
CBOE = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/'
ROSTER_SHA = 'cf2f61b6416872e4ab46d0522486ad931be01460d54c51164b711cd9867b1a72'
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


def monthly_rollover(cutoff, year, cal):
    roster_bytes = (HERE/'frozen-2026-roster.json').read_bytes()
    if sha256(roster_bytes).hexdigest() != ROSTER_SHA:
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
    by_type, digests = {}, {}
    for basis in ('raw','split'):
        bars, digests[basis] = alpaca_pages(names, begin, end, adjustment=basis)
        by_type[basis] = completed_bars(bars, names, sessions)
    vectors=[]
    for member in members:
        s=member['symbol']
        facts, reason = features({basis: rows[s] for basis, rows in by_type.items()},sessions,cutoff)
        if not facts and reason in ('PRICE_BELOW3','ADV_BELOW2M'):
            continue
        if not facts:
            raise ValueError('monthly_member_inputs_unverified:'+s+':'+str(reason))
        vectors.append(dict(member,features=facts))
    return dict(november_signal_asof=cutoff,selected=choose(vectors,'MOM5'),source_digests=digests)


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
    volatility, hashes = {}, {}
    for s in ('VIX', 'VXN'):
        with urlopen(CBOE + s + '_History.csv', timeout=20) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError('volatility_response_too_large')
        volatility[s] = prior_volatility(data.decode(), prior)
        hashes[s] = sha256(data).hexdigest()
    return dict(session=day, known_through=prior, strategy_sha256=FROZEN_SHA,
                fetched_at=datetime.now(timezone.utc).isoformat(), prior_state=states[prior].state,
                regime=states[prior].state, regimes_by_close={d: r.state for d,r in states.items()},
                stress=volatility['VIX'] >= 30 or volatility['VXN'] >= 35, volatility=volatility,
                recovery_streak=recovery_streak,
                basket=monthly['selected'], market={symbol: dict(previous_close=rows[symbol][prior]['c'],
                    ma200=sum(rows[symbol][day]['c'] for day in sessions[-200:])/200) for symbol in basket},
                daily_close={symbol: {s: row['c'] for s,row in series.items()} for symbol,series in rows.items()},
                source_digests=dict(qqq=raw_hash, stocks=split_hash, volatility=hashes,
                                    monthly=monthly.get('source_digests')))


if __name__ == '__main__':
    now = datetime.now(ET)
    result=fetch_inputs(now.date().isoformat(), json.loads((HERE/'market-recheck-20261123.json').read_text()), now)
    with (HERE/f'daily-live-inputs-{result["session"]}.json').open('x') as output:
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps({k: result[k] for k in ('session','known_through','prior_state','stress','volatility')}))
