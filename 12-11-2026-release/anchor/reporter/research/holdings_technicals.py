"""Completed-bar technical evidence shared by the report-only analysts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from itertools import groupby
import json
from math import isfinite
from statistics import mean
from urllib.parse import urlencode
import re
import time as clock_time

import requests
from etf.calendar import ET, exchange
from research.holdings_focus import FUNDS, issuer_identity, top_companies
from research.ledger import digest, read_seal, seal

PERIODS = ('daily', 'five_sessions', 'weekly', 'monthly')
FIELDS = ('open', 'high', 'low', 'close', 'volume')
EVIDENCE_ID = 'derived:shared:top10:technicals'


def universe(snapshots):
    funds, companies = {}, []
    for fund in (f for f in FUNDS if f in snapshots):
        snapshot = snapshots[fund]
        try:
            top = top_companies(snapshot, 10)
            weights = {row['symbol']:row['weight'] for row in snapshot['source_positions'] if row['equity']}
            if any(not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,9}', s) for row in top for s in row['symbols']):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        funds[fund] = {key:snapshot[key] for key in ('as_of','source_url','raw_sha256')}
        funds[fund]['top_weight_pct'] = round(sum(c['weight_pct'] for c in top), 2)
        for rank, row in enumerate(top, 1):
            identity = issuer_identity(row['name'])
            symbols = set(row['symbols'])
            company = next((c for c in companies if fund not in c['weights_pct'] and
                            (identity == issuer_identity(c['name']) or symbols & c['classes'].keys())), None)
            if company is None:
                company = dict(name=row['name'], weights_pct={}, ranks={}, classes={})
                companies.append(company)
            for s in symbols:
                company['classes'][s] = company['classes'].get(s,0) + weights[s]
            company['weights_pct'][fund] = round(row['weight_pct'], 4)
            company['ranks'][fund] = rank
    for company in companies:
        classes = company.pop('classes')
        company['symbols'] = sorted(classes, key=lambda s:(-classes[s], s))
        company['ticker'] = company['symbols'][0]
    return funds, sorted(companies, key=lambda c:c['ticker'])


def fetch(url):
    with requests.get(url, headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'},
                      timeout=(2.5,4), allow_redirects=False, stream=True) as response:
        if response.status_code != 200:
            raise ValueError('PRICE_HTTP_'+str(response.status_code))
        raw = bytearray()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw) > 1_000_000:
                raise ValueError('PRICE_PAYLOAD_TOO_LARGE')
        return bytes(raw)


def daily_bars(body, ticker, reference, start):
    chart = body['chart']['result'][0]
    meta = chart['meta']
    if (meta['symbol'],meta['currency'],meta.get('instrumentType')) != (ticker,'USD','EQUITY'):
        raise ValueError('PRICE_IDENTITY_MISMATCH')
    quote = chart['indicators']['quote'][0]
    result = []
    for index, stamp in enumerate(chart['timestamp']):
        day = datetime.fromtimestamp(stamp,ET).date().isoformat()
        if not start <= day <= reference:
            continue
        prices = tuple(quote[key][index] for key in FIELDS)
        o,h,l,c,v = prices
        if (any(type(x) not in (float,int) or not isfinite(x) or x<=0 for x in prices[:4])
                or not l<=min(o,c)<=max(o,c)<=h or type(v) is not int or v<0):
            raise ValueError('INVALID_OHLCV')
        result.append((day,*prices))
    dates = [row[0] for row in result]
    if (not dates or dates[-1] != reference or
            dates != list(exchange().sessions_in_range(dates[0],reference).strftime('%Y-%m-%d'))):
        raise ValueError('MISSING_OR_STALE_SESSION')
    return result


def completed_bars(daily, period):
    if period == 'daily':
        return daily
    cal = exchange()
    def key(day):
        if period == 'five_sessions':
            return cal.sessions.get_loc(day)//5
        return date.fromisoformat(day).isocalendar()[:2] if period == 'weekly' else day[:7]

    previous = cal.previous_session(daily[0][0]).strftime('%Y-%m-%d')
    following = cal.next_session(daily[-1][0]).strftime('%Y-%m-%d')
    groups = [(group_key,list(rows)) for group_key,rows in groupby(daily,key=lambda row:key(row[0]))]
    return [(rows[-1][0],rows[0][1],max(r[2] for r in rows),min(r[3] for r in rows),rows[-1][4],
             sum(r[5] for r in rows)) for group_key,rows in groups if group_key not in (key(previous),key(following))]


def smoothed(values, length, alpha):
    value = mean(values[:length])
    result = [value]
    for current in values[length:]:
        value += alpha*(current-value)
        result.append(value)
    return result


def indicators(bars):
    if len(bars)<34:
        return None
    close = [r[4] for r in bars]
    fast = smoothed(close,12,2/13)
    slow = smoothed(close,26,2/27)
    macd = [f-s for f,s in zip(fast[14:],slow)]
    signal = smoothed(macd,9,2/10)[-1]
    histogram = macd[-1]-signal
    changes = [now-prev for prev,now in zip(close,close[1:])]
    gain = smoothed([max(d,0) for d in changes],14,1/14)[-1]
    loss = smoothed([max(-d,0) for d in changes],14,1/14)[-1]
    rsi = 100*gain/(gain+loss) if gain+loss else 50
    k = d = 50.
    for index in range(8,len(bars)):
        window = bars[index-8:index+1]
        high,low = max(r[2] for r in window),min(r[3] for r in window)
        rsv = 100*(close[index]-low)/(high-low) if high>low else 50
        k = (2*k+rsv)/3
        d = (2*d+k)/3
    sma20 = mean(close[-20:])
    true_ranges = [max(h-l,abs(h-prev[4]),abs(l-prev[4]))
                   for prev,(_,_,h,l,_,_) in zip(bars,bars[1:])]
    vol_base = mean(row[5] for row in bars[-21:-1])
    trend = ('UP' if close[-1]>sma20 and histogram>0 else
             'DOWN' if close[-1]<sma20 and histogram<0 else 'MIXED')
    return dict(end=bars[-1][0],bars=len(bars),close=round(close[-1],4),trend=trend,
                sma20=round(sma20,4),sma50=round(mean(close[-50:]),4) if len(bars)>=50 else None,
                macd=round(macd[-1],5),signal=round(signal,5),histogram=round(histogram,5),
                k=round(k,2),d=round(d,2),j=round(3*k-2*d,2),rsi14=round(rsi,2),
                atr14_pct=round(100*smoothed(true_ranges,14,1/14)[-1]/close[-1],2),
                relative_volume20=round(bars[-1][5]/vol_base,2) if vol_base else None)


def collect(snapshots, folder, reference, *, fetch_missing, getter=fetch,
            clock=lambda:datetime.now(timezone.utc)):
    funds, companies = universe(snapshots)
    if not funds:
        return None
    start = (date.fromisoformat(reference)-timedelta(days=2192)).isoformat()
    start_at = datetime.combine(date.fromisoformat(start),time.min,ET)
    end_at = datetime.combine(date.fromisoformat(reference)+timedelta(days=1),time.min,ET)
    query = urlencode(dict(period1=int(start_at.timestamp()),period2=int(end_at.timestamp()),interval='1d'))
    deadline = clock_time.monotonic()+8

    def analyze(company):
        ticker = company['ticker']
        path = folder/(ticker+'.json')
        url = 'https://query1.finance.yahoo.com/v8/finance/chart/'+ticker+'?'+query
        try:
            if path.exists():
                receipt = read_seal(path)['payload']
                if receipt['url']!=url or datetime.fromisoformat(receipt['retrieved_at'])>clock():
                    raise ValueError('PRICE_RECEIPT_MISMATCH')
                daily = daily_bars(receipt['body'],ticker,reference,start)
            elif fetch_missing and clock_time.monotonic()<deadline:
                raw = getter(url)
                receipt = dict(url=url,raw_sha256=sha256(raw).hexdigest(),
                               retrieved_at=clock().isoformat(),body=json.loads(raw))
                daily = daily_bars(receipt['body'],ticker,reference,start)
                seal(path,receipt)
            else:
                return dict(company,periods={},error='PRICE_NOT_COLLECTED')
            return dict(company,periods={p:indicators(completed_bars(daily,p)) for p in PERIODS},
                        source={k:receipt[k] for k in ('url','raw_sha256','retrieved_at')})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError) as error:
            reason = str(error)
            return dict(company,periods={},error=reason if re.fullmatch(r'[A-Z_0-9]+',reason) else 'PRICE_UNAVAILABLE')

    with ThreadPoolExecutor(max_workers=10) as pool:
        companies = list(pool.map(analyze,companies))
    for fund, summary in funds.items():
        members = [c for c in companies if fund in c['weights_pct']]
        summary['periods'] = {}
        for period in PERIODS:
            observed = [(c['weights_pct'][fund],c['periods'][period]['trend'])
                        for c in members if c['periods'].get(period)]
            summary['periods'][period] = dict(covered=len(observed),
                **{direction+'_weight_pct':round(sum(w for w,t in observed if t==direction),2)
                   for direction in ('UP','DOWN','MIXED')})
    facts = dict(funds=funds, companies=companies, periods=list(PERIODS))
    return dict(id=EVIDENCE_ID,role='SHARED',scope=sorted(funds),kind='top_holdings_technicals',
                origin_id='market-price:yahoo:constituents',raw_sha256=digest(facts),as_of=reference,
                hash_scope='Computed record; source response hashes are attached per issuer.',
                available_at=clock().isoformat(),facts=facts,
                methodology='Issuer weights are absolute fund NAV percentages. One chart per issuer, using the highest combined fund weight share class. '
                'Yahoo USD split-adjusted OHLC, no dividend adjustment. Daily / fixed blocks of five exchange sessions / calendar week / calendar month. '
                'Only complete bars. MACD(12,26,9), KDJ(9,3,3), Wilder RSI/ATR(14), SMA20/50, volume vs prior 20 bars. '
                'UP requires close above SMA20 and positive MACD histogram; DOWN requires both reversed. '
                'Source is shared by both analysts; derived trends cannot confirm ETF quotes, valuation or trading permission.')


def prompt_facts(row):
    """Keep full calculations in the seal and a small comparable matrix in each prompt."""
    facts = row['facts']
    metrics = ('end','trend','histogram','k','d','j','rsi14')
    return dict(row,facts=dict(funds={fund:{'as_of':s['as_of'],'top_weight_pct':s['top_weight_pct'],
                    'periods':s['periods']} for fund,s in facts['funds'].items()},
        columns=list(metrics),
        periods=facts['periods'], companies=[
            [c['ticker'],c['weights_pct'],[
                [b[k] for k in metrics] if (b:=c['periods'].get(p)) else None
                for p in PERIODS]] for c in facts['companies']]))
