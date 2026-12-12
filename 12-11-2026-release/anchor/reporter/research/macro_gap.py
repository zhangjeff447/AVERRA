"""Recover report-only macro facts from dated, validated public FRED series."""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
from io import StringIO
from math import isfinite
from pathlib import Path

import requests
from etf.calendar import ET
from research.ledger import seal, read_seal

SERIES = {
    'DFF':('fed_funds',14), 'DGS2':('dgs2',14), 'DGS10':('dgs10',14),
    'T10Y2Y':('t10y2y',14), 'NFCI':('nfci',21), 'CPIAUCSL':('inflation_yoy',75),
}
URL = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id='


def parse(raw, series, day):
    reader = csv.DictReader(StringIO(raw.decode('utf-8-sig')))
    header = reader.fieldnames
    if header not in (['observation_date',series],['DATE',series]):
        raise ValueError('fred_identity_mismatch')
    cutoff = date.fromisoformat(day)
    key, max_age = SERIES[series]
    values = {}
    for row in reader:
        stamp = date.fromisoformat(row[header[0]])
        if stamp>cutoff or row[series] in ('','.','nan'):
            continue
        value = float(row[series])
        if not isfinite(value) or stamp in values:
            raise ValueError('invalid_fred_series')
        values[stamp] = value
    latest = max(values)
    value = values[latest]
    if (cutoff-latest).days>max_age:
        raise ValueError('fred_series_stale')
    if key=='inflation_yoy':
        # CPI can have a missing month. Look up the same month a year earlier.
        prior = values[latest.replace(year=latest.year-1)]
        if prior<=0 or value<=0 or latest.day!=1:
            raise ValueError('invalid_cpi_levels')
        value = 100*(value/prior-1)
    return dict(field=key,value=round(value,4),observed_on=latest.isoformat())


def get(url):
    with requests.get(url,timeout=(2.5,4),allow_redirects=False,stream=True) as response:
        if response.status_code!=200:
            raise ValueError('fred_unavailable')
        raw = bytearray()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw)>1_000_000:
                raise ValueError('fred_payload_too_large')
        return bytes(raw)


def records(root, day, cutoff, *, fetch=False, getter=get, clock=lambda:datetime.now(timezone.utc)):
    folder = Path(root)/'state/macro-recovery'/day
    def one(series):
        path = folder/(series+'.json')
        try:
            if path.exists():
                row = read_seal(path)['payload']
            elif fetch:
                url = URL+series
                raw = getter(url)
                facts = parse(raw,series,day)
                row = dict(id='macro:B:FRED:'+series,role='B',scope=['QQQ','SMH','TQQQ'],
                    kind='macro_observations',as_of=facts['observed_on'],available_at=clock().isoformat(),
                    origin_id='macro:FRED:'+series,raw_sha256=sha256(raw).hexdigest(),source_url=url,
                    facts=facts,methodology='Current published series, available after collection only; no historical vintage claim.'
                    +(' Seasonally adjusted CPI-U, same-month year-on-year.' if series=='CPIAUCSL' else ''))
                seal(path,row)
            else:
                return None
            if datetime.fromisoformat(row['available_at'])<=(clock() if fetch else cutoff):
                return row
        except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
            return None
    if fetch and cutoff.astimezone(ET).date().isoformat()==day:
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(one,SERIES))
    else:
        rows = [one(series) for series in SERIES]
    return [row for row in rows if row is not None]
