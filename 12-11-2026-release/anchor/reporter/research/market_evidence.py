"""Read-only market corroboration and intraday evidence for the ETF report."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from math import isfinite
from statistics import median

from etf.calendar import ET, exchange, previous_session
from report_calendar import scheduled
from research.moomoo_evidence import fetch, token
from valuation_refresh import atomic_json
from research.tqqq_risk import profile, record_close


FIVE_MINUTES = timedelta(minutes=5)
SYMBOLS = ('QQQ', 'SMH')
# Confirmed by ProShares, effective before the 2025-11-20 open.
CONFIRMED_SPLITS = {'TQQQ': {20251120: 2}}


def session_bar_ends(day):
    cal = exchange()
    opened = cal.session_open(day).to_pydatetime().astimezone(ET)
    closed = cal.session_close(day).to_pydatetime().astimezone(ET)
    return [opened + i * FIVE_MINUTES for i in range(1, (closed-opened)//FIVE_MINUTES + 1)]


def previous_days(day, count):
    return list(exchange().sessions_window(day, -(count+1)).strftime('%Y-%m-%d'))[:-1]


def rows(receipt):
    if receipt['body']['ret_code'] != 0:
        raise ValueError('provider_unavailable')
    return receipt['body']['data']['kline_list']


def prior_levels(receipt, day):
    # Use split-adjusted dollar bars without dividend adjustments.
    expected = [int(d.replace('-', '')) for d in previous_days(day, 20)]
    history = [r for r in rows(receipt) if r['date'] in expected]
    if [r['date'] for r in history] != expected:
        raise ValueError('incomplete_daily_history')
    for r in history:
        if not all(isfinite(r[k]) and r[k] > 0 for k in ('open','high','low','close')):
            raise ValueError('invalid_daily_price')
        if not r['low'] <= min(r['open'],r['close']) <= max(r['open'],r['close']) <= r['high']:
            raise ValueError('invalid_daily_ohlc')
    if any(expected[0] < d <= expected[-1] for d in CONFIRMED_SPLITS.get(receipt['symbol'],{})):
        raise ValueError('daily_level_window_contains_split')
    return min(r['low'] for r in history), max(r['high'] for r in history)


def observe(daily, intraday, cutoff):
    """Calculate confirmation from bars that completed by the observation cutoff."""
    if cutoff.tzinfo is None or daily['symbol'] != intraday['symbol']:
        raise ValueError('missing_timezone_or_symbol_mismatch')
    cutoff = cutoff.astimezone(ET)
    day = cutoff.date().isoformat()
    closed = exchange().session_close(day).to_pydatetime().astimezone(ET)
    cutoff = min(cutoff, closed+timedelta(seconds=30))
    support, breakout = prior_levels(daily, day)
    days = previous_days(day, 3) + [day]
    expected = {d:session_bar_ends(d) for d in days}
    completed = [t for t in expected[day] if t <= cutoff-timedelta(seconds=30)]
    if len(completed) < 2 or cutoff-completed[-1] > FIVE_MINUTES+timedelta(seconds=30):
        raise ValueError('no_current_completed_window')
    bars = {}
    previous_close=rows(daily)[-1]['close']
    for row in rows(intraday):
        if row['code'] != 'US.'+intraday['symbol']:
            raise ValueError('wrong_minute_symbol')
        stamp = datetime.fromtimestamp(row['time_key']/1000, ET)
        d = stamp.date().isoformat()
        if d not in expected or stamp > completed[-1]:
            continue
        if stamp not in expected[d] or stamp in bars or row['date'] != int(d.replace('-','')):
            raise ValueError('invalid_or_duplicate_minute_timestamp')
        o, h, l, c = (row[k+'_price'] for k in ('open','high','low','close'))
        if not all(isfinite(x) and x>0 for x in (o,h,l,c)) or not l<=min(o,c)<=max(o,c)<=h:
            raise ValueError('invalid_minute_ohlc')
        volume = row['volume']
        if type(volume) is not int or volume < 0:
            raise ValueError('invalid_minute_volume')
        if stamp==completed[0] and abs(row['last_close_price']-previous_close)>.01:
            raise ValueError('intraday_share_basis_mismatch')
        bars[stamp] = (c, volume)
    if any(t not in bars for t in completed):
        raise ValueError('missing_current_minute')
    if any(t not in bars for d in days[:-1] for t in expected[d]):
        raise ValueError('missing_volume_baseline')
    events = {}
    last_below = False
    for prev, stamp in zip(completed,completed[1:]):
        c1,c2 = bars[prev][0],bars[stamp][0]
        if c1 < support and c2 < support and not last_below:
            events['support_break'] = stamp.isoformat()
            last_below = True
        if c1 >= support and c2 >= support and last_below:
            events['support_reclaim'] = stamp.isoformat()
            last_below = False
        offset = expected[day].index(stamp)
        previous_volumes = [bars[expected[d][offset]][1]
                            for d in days[:-1] if offset < len(expected[d])]
        if len(previous_volumes)!=3 or median(previous_volumes)<=0:
            continue
        volume_ratio = bars[stamp][1]/median(previous_volumes)
        if c1 > breakout and c2 > breakout and volume_ratio >= 1.5:
            events.setdefault('volume_breakout',dict(at=stamp.isoformat(),volume_ratio=round(volume_ratio,3)))
    return dict(through=completed[-1].isoformat(),bars=len(completed),
                support=support,breakout=breakout,events=events,
                latest_close=bars[completed[-1]][0])


def crosscheck_daily(moomoo, yahoo, through):
    """Compare price OHLC on the archived Yahoo split-adjusted share basis."""
    cutoff = int(through.replace('-',''))
    chart = yahoo['chart']['result'][0]
    if chart['meta']['symbol'] != moomoo['symbol'] or chart['meta']['currency'] != 'USD':
        raise ValueError('yahoo_symbol_or_currency_mismatch')
    quote = chart['indicators']['quote'][0]
    fields = ('open','high','low','close')
    by_date = {int(datetime.fromtimestamp(stamp, ET).strftime('%Y%m%d')):i
               for i,stamp in enumerate(chart['timestamp'])}
    source = [r for r in rows(moomoo) if r['date'] <= cutoff]
    expected = {int(d.replace('-','')) for d in previous_days(
        exchange().next_session(through).strftime('%Y-%m-%d'), len(source))}
    if not source or [r['date'] for r in source]!=sorted(expected) or not expected<=by_date.keys():
        raise ValueError('daily_overlap_incomplete')
    published={int(datetime.fromtimestamp(r['date'],ET).strftime('%Y%m%d')):float(r['numerator'])/float(r['denominator'])
               for r in chart.get('events',{}).get('splits',{}).values()}
    splits={d:ratio for d,ratio in CONFIRMED_SPLITS.get(moomoo['symbol'],{}).items() if min(expected)<d<=cutoff}
    if splits!={d:ratio for d,ratio in published.items() if min(expected)<d<=cutoff}:
        raise ValueError('unreconciled_split')
    differences = []
    for row in source:
        d = row['date']
        factor=1
        for effective,ratio in splits.items():
            if d<effective:
                factor*=ratio
        for k in fields:
            primary, check = float(quote[k][by_date[d]]), float(row[k])/factor
            if not all(isfinite(v) and v > 0 for v in (primary,check)):
                raise ValueError('invalid_daily_comparison')
            if abs(primary-check) > 0.01:
                differences.append(dict(date=d,field=k,yahoo=round(primary,5),moomoo=round(check,5)))
    return dict(sessions=len(source),through=through,close_usd=source[-1]['close'],price_tolerance_usd=0.01,
                compared_fields=list(fields),differences=differences)


def collect(root, day, slot, *, clock=lambda:datetime.now(timezone.utc), getter=fetch):
    """Read at most six fixed quote routes, before the independent analysis seal."""
    now=clock()
    if now.astimezone(ET).date().isoformat()!=day or scheduled(now)!=slot:
        return {}
    state=Path(root)/'state/moomoo'
    try:
        access=token(state/'grant.json',now)
        folder=state/'market'/day
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        observed=now.isoformat()
        receipt_path=folder/(slot.replace(':','-')+'.json')
        if receipt_path.exists():
            return json.loads(receipt_path.read_text())
    except (OSError, ValueError, TypeError, KeyError):
        return {}

    reference=previous_session(day)

    def get(symbol,kind):
        cache=folder/(symbol+'-daily.json')
        if kind=='daily' and cache.exists():
            try:
                return symbol,kind,json.loads(cache.read_text())
            except (OSError,ValueError):
                pass
        params=dict(ktype=2,autype=0,num=300,end=reference) if kind=='daily' else dict(
            ktype=6,autype=0,num=370,extended_time=0)
        endpoint='history-kline' if kind=='daily' else 'cur-kline'
        route='/api/v1.0/quote/US.'+symbol+'/'+endpoint+'?'+urlencode(params)
        try:
            body,sha=getter(route,token=access)
            result=dict(symbol=symbol,source_route=route,raw_sha256=sha,available_at=clock().isoformat(),body=body)
            if not rows(result):
                return symbol,kind,None
            if kind=='daily':
                atomic_json(cache,result)
            return symbol,kind,result
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            return symbol,kind,None

    result=dict(observed_at=observed,symbols={s:{} for s in SYMBOLS})
    with ThreadPoolExecutor(max_workers=6) as pool:
        for symbol,kind,receipt in pool.map(lambda args:get(*args),
                [(s,k) for s in SYMBOLS for k in ('daily','minute')]):
            if receipt is not None:
                result['symbols'][symbol][kind]=receipt
    try:
        atomic_json(receipt_path,result)
    except (OSError,ValueError,TypeError):
        return {}
    return result


def records(root, pair, snapshot):
    """Admit compact A evidence and share it with B only after initial seals."""
    if not isinstance(snapshot,dict) or not snapshot:
        return []
    try:
        observed=datetime.fromisoformat(snapshot['observed_at'])
        cutoff=datetime.fromisoformat(pair['data_cutoff'])
        day=pair['observation_session']
        if observed.astimezone(ET).date().isoformat()!=day or not timedelta(0)<=cutoff-observed<=timedelta(minutes=3):
            return []
    except (ValueError, TypeError, KeyError):
        return []
    result=[]
    for symbol, inputs in snapshot.get('symbols',{}).items():
        if symbol not in SYMBOLS:
            continue
        try:
            daily=inputs['daily']
            received=datetime.fromisoformat(daily['available_at'])
            if daily['symbol']!=symbol or received.astimezone(ET).date().isoformat()!=day or received>cutoff:
                continue
            yahoo_path=Path(root)/'engine/state/daily-market'/(day+'-prior')/(symbol+'.raw')
            yahoo_raw=yahoo_path.read_bytes()
            facts=crosscheck_daily(daily,json.loads(yahoo_raw),pair['a']['date'])
            if facts['sessions']<260 or facts['differences']:
                continue
            result.append(dict(id='source:A:moomoo:daily:'+symbol,role='A',scope=[symbol],
                kind='independent_price_history',as_of=pair['a']['date'],available_at=daily['available_at'],
                origin_id='market-price:'+symbol,raw_sha256=daily['raw_sha256'],
                facts={**facts,'yahoo_raw_sha256':hashlib.sha256(yahoo_raw).hexdigest()},
                methodology='Same USD share basis, completed OHLC only; do not infer dividend or volume agreement. Exchange tape lineage may overlap.'))
            if symbol=='TQQQ':
                try:
                    risk=profile(json.loads(yahoo_raw),pair['a']['date'],facts['sessions'])
                    try:
                        risk['prospective_protocol']['verified_close_observations']=record_close(
                            root,pair['a']['date'],cutoff,hashlib.sha256(yahoo_raw).hexdigest(),
                            daily['raw_sha256'],facts['close_usd'])
                    except OSError:
                        risk['prospective_protocol']['verified_close_observations']=None
                    result.append(dict(id='derived:A:tqqq:holding-risk',role='A',scope=['TQQQ'],
                        kind='historical_holding_risk',as_of=pair['a']['date'],origin_id='market-price:TQQQ',
                        raw_sha256=hashlib.sha256(yahoo_raw).hexdigest(),facts=risk,
                        methodology='Dividend- and split-adjusted historical close series. Overlapping holding windows; no strategy or future-return claim.'))
                except (ValueError,TypeError,KeyError,OverflowError):
                    pass
            minute=inputs['minute']
            arrival=datetime.fromisoformat(minute['available_at'])
            if minute['symbol']!=symbol or not observed<=arrival<=cutoff:
                continue
            intraday=observe(daily,minute,observed)
            result.append(dict(id='source:A:moomoo:intraday:'+symbol,role='A',scope=[symbol],
                kind='intraday_report_only',as_of=day,available_at=minute['available_at'],
                origin_id='market-price:'+symbol,raw_sha256=minute['raw_sha256'],
                facts=intraday,methodology='20 completed daily dollar bars, two 5-minute closes, and 1.5x same-time median volume over three prior sessions. Intraday observation has no trading authority.'))
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            continue
    return result
