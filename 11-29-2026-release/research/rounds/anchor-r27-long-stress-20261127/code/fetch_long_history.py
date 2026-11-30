"""R27: download long-history public data for the momentum stress test (read-only, stdlib only).

Kenneth R. French Data Library (Dartmouth): daily 10 portfolios formed on prior 12-2 month returns,
daily Fama/French 3 factors, daily momentum factor. FRED: VXNCLS (Nasdaq-100 volatility, 2001+),
VIXCLS (1990+). Run on the Mac:  python3 fetch_long_history.py
Output, next to this file: data/*.zip, data/*.csv, data/fetch-report.json
"""
import hashlib
import json
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / 'data'
FRENCH = 'https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/'
FILES = {
    '10_Portfolios_Prior_12_2_Daily_CSV.zip': FRENCH + '10_Portfolios_Prior_12_2_Daily_CSV.zip',
    'F-F_Research_Data_Factors_daily_CSV.zip': FRENCH + 'F-F_Research_Data_Factors_daily_CSV.zip',
    'F-F_Momentum_Factor_daily_CSV.zip': FRENCH + 'F-F_Momentum_Factor_daily_CSV.zip',
    'VXNCLS.csv': 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=VXNCLS',
    'VIXCLS.csv': 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS',
}


def get(url, tries=5):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Averra personal research'})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception as exc:
            last = exc
            time.sleep(2 ** attempt)
    raise RuntimeError(f'failed {url}: {last}')


def main():
    OUT.mkdir(exist_ok=True)
    report = {}
    for name, url in FILES.items():
        data = get(url)
        (OUT / name).write_bytes(data)
        report[name] = dict(url=url, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        print(name, len(data), 'bytes', flush=True)
    report['fetched_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    (OUT / 'fetch-report.json').write_text(json.dumps(report, indent=1))
    print('done')


if __name__ == '__main__':
    main()
