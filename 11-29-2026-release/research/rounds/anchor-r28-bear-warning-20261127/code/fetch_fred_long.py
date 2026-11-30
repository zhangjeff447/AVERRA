"""R28: download long FRED macro series (public, stdlib only). Run on the Mac: python3 fetch_fred_long.py
Output: data/<SERIES>.csv and data/fetch-report.json. Retries with backoff; failures are listed, never renamed."""
import hashlib, json, time, urllib.request
from pathlib import Path
HERE = Path(__file__).resolve().parent; OUT = HERE/'data'
SERIES = ['DGS10', 'DGS2', 'DGS3MO', 'GS10', 'TB3MS', 'T10Y2Y', 'T10Y3M', 'BAA10Y', 'BAA', 'AAA', 'UNRATE', 'ICSA',
          'NFCI', 'FEDFUNDS', 'DFF', 'CPIAUCSL', 'USREC']
def get(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Averra personal research'})
            with urllib.request.urlopen(req, timeout=90) as r: return r.read()
        except Exception as exc:
            last = exc; time.sleep(3*2**i)
    raise RuntimeError(str(last))
OUT.mkdir(exist_ok=True); rep = {}
for s in SERIES:
    try:
        data = get(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={s}')
        (OUT/f'{s}.csv').write_bytes(data); rep[s] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                                                          first=data.decode().splitlines()[1][:10], last=data.decode().splitlines()[-1][:10])
    except Exception as exc:
        rep[s] = dict(error=str(exc)[:200])
    print(s, rep[s], flush=True); time.sleep(1)
(OUT/'fetch-report.json').write_text(json.dumps(rep, indent=1)); print('done')
