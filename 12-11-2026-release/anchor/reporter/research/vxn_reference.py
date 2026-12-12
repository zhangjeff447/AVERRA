"""Date-validated VXN closes for report display only."""
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from io import StringIO
import math
from pathlib import Path
import re
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from research.ledger import read_seal, seal

ET = ZoneInfo('America/New_York')
DASHBOARD = 'https://www.cboe.com/data/quotes/vxn/metrics'
CBOE = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/VXN_History.csv'
FRED = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=VXNCLS'
SOURCES = {DASHBOARD, CBOE, FRED}


def get(url):
    with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': '*/*'}), timeout=7) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError('vxn_response_too_large')
    return body.decode('utf-8-sig')


def close_value(value):
    p = float(value)
    if not math.isfinite(p) or not 0 < p < 200:
        raise ValueError('vxn_close_invalid')
    return p


def daily_value(text, day, url):
    reader = csv.DictReader(StringIO(text))
    fields = reader.fieldnames or []
    if url == CBOE and 'DATE' in fields and 'CLOSE' in fields:
        key = datetime.fromisoformat(day).strftime('%m/%d/%Y')
        values = [r['CLOSE'] for r in reader if r['DATE'] == key]
    elif url == FRED and 'VXNCLS' in fields and fields[0] in ('observation_date', 'DATE'):
        key = fields[0]
        values = [r['VXNCLS'] for r in reader if r[key] == day]
    else:
        raise ValueError('vxn_csv_identity')
    if len(values) != 1:
        raise ValueError('vxn_day_unavailable')
    return close_value(values[0])


def dashboard_value(html, day):
    text = ' '.join(unescape(re.sub(r'<[^>]+>', ' ', html)).split())
    if not re.search(r'(?:NASDAQ.?100|Nasdaq.?100).*?(?:\^VXN|\bVXN\b)', text, re.I):
        raise ValueError('vxn_dashboard_identity')
    quote = re.search(r'Last Sale\s+(\d+(?:\.\d+)?)\s+Time of Last Sale\s+'
                      r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?[+-]\d\d:\d\d)', text)
    if not quote:
        raise ValueError('vxn_dashboard_not_rendered')
    at = datetime.fromisoformat(quote[2]).astimezone(ET)
    # VXN's standard close is 16:15 ET. The historical CSV handles shortened sessions.
    if at.date().isoformat() != day or (at.hour, at.minute) != (16, 15):
        raise ValueError('vxn_dashboard_not_final')
    return close_value(quote[1]), at.isoformat()


def reference(root, day, cutoff, *, fetch=False, getter=get):
    path = Path(root) / 'state/vxn' / f'{day}.json'
    try:
        row = read_seal(path)['payload']
        stamp = datetime.fromisoformat(row['available_at'])
        if stamp <= cutoff and row['as_of'] == day and row['symbol'] == 'VXN' and row['source_url'] in SOURCES:
            close_value(row['close'])
            return row
        return None
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        pass
    if not fetch:
        return None

    def read(url):
        try:
            raw = getter(url)
            return dashboard_value(raw, day) if url == DASHBOARD else (daily_value(raw, day, url), None)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    try:
        urls = (CBOE, FRED, DASHBOARD)
        with ThreadPoolExecutor(max_workers=len(urls)) as pool:
            rows = list(pool.map(read, urls))
        for url, item in zip(urls, rows, strict=True):
            if item is None:
                continue
            price, at = item
            received = datetime.now(timezone.utc)
            row = dict(as_of=day, symbol='VXN', close=price, observed_at=at,
                       available_at=received.isoformat(), source_url=url)
            try:
                seal(path, row)
            except FileExistsError:
                return reference(root, day, received)
            return row
    except OSError:
        pass
    return None
