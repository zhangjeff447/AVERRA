"""Completed daily dollar, gold, equity and oil observations for Agent B."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from urllib.parse import urlencode

from etf.calendar import ET, exchange, previous_session
from research.holdings_technicals import fetch
from research.ledger import read_seal, seal


INSTRUMENTS = {'DXY':('DX-Y.NYB','INDEX'), 'GLD':('GLD','ETF'), 'VOO':('VOO','ETF'),
               'WTI':('CL=F','FUTURE')}
KIND = 'cross_market_daily'


def close_changes(body, symbol, instrument_type, sessions):
    chart = body['chart']['result'][0]
    meta = chart['meta']
    if (meta['symbol'],meta['instrumentType'],meta['currency'],meta['exchangeTimezoneName'],
            meta['dataGranularity']) != (symbol,instrument_type,'USD','America/New_York','1d'):
        raise ValueError('cross_market_identity_mismatch')
    closes = {}
    for stamp, close in zip(chart['timestamp'],chart['indicators']['quote'][0]['close'],strict=True):
        session = datetime.fromtimestamp(stamp,ET).date().isoformat()
        if session not in sessions:
            continue
        if session in closes or type(close) not in (int,float) or not isfinite(close) or close<=0:
            raise ValueError('cross_market_invalid_close')
        closes[session] = close
    if any(session not in closes for session in sessions):
        raise ValueError('cross_market_sessions_missing')
    latest = closes[sessions[-1]]
    return dict(close=round(latest,4), change_1d_pct=round(100*(latest/closes[sessions[-2]]-1),4),
                change_5d_pct=round(100*(latest/closes[sessions[0]]-1),4))


def records(root, day, cutoff, *, fetch_missing=False, getter=fetch,
            clock=lambda:datetime.now(timezone.utc)):
    if cutoff.tzinfo is None or cutoff.astimezone(ET).date().isoformat()!=day:
        return []
    reference = previous_session(day)
    calendar = exchange()
    index = calendar.sessions.get_loc(reference)
    sessions = tuple(calendar.sessions[index-5:index+1].strftime('%Y-%m-%d'))
    start = datetime.combine(date.fromisoformat(sessions[0]),time.min,ET)
    end = datetime.combine(date.fromisoformat(reference)+timedelta(days=1),time.min,ET)
    query = urlencode(dict(period1=int(start.timestamp()),period2=int(end.timestamp()),interval='1d'))
    folder = Path(root)/'state/cross-market'/day

    def one(item):
        key,(symbol,instrument_type) = item
        path = folder/(key+'.json')
        url = f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?{query}'
        try:
            if path.exists():
                record = read_seal(path)['payload']
            elif fetch_missing:
                raw = getter(url)
                facts = close_changes(json.loads(raw),symbol,instrument_type,sessions)
                record = dict(id='cross:B:'+key,role='B',kind=KIND,scope=['QQQ','SMH'],
                              origin_id='market-price:yahoo:'+symbol,source_url=url,raw_sha256=sha256(raw).hexdigest(),
                              as_of=reference,available_at=clock().isoformat(),
                              facts=dict(facts,instrument=key))
                seal(path,record)
            else:
                return None
            if (record['id']=='cross:B:'+key and record['as_of']==reference
                    and datetime.fromisoformat(record['available_at'])<=(clock() if fetch_missing else cutoff)):
                return record
        except (OSError,ValueError,KeyError,TypeError,IndexError,OverflowError):
            return None

    if fetch_missing:
        with ThreadPoolExecutor(max_workers=len(INSTRUMENTS)) as pool:
            rows = list(pool.map(one,INSTRUMENTS.items()))
    else:
        rows = [one(item) for item in INSTRUMENTS.items()]
    return [row for row in rows if row is not None]
