"""Download historical earnings-release dates for the Anchor research universe from SEC EDGAR.

Source: EDGAR company submissions (public, free). An earnings release is an 8-K / 8-K/A whose
item list contains 2.02 ("Results of Operations and Financial Condition"). The acceptance time
tells whether the market can react the same session (before 09:30 ET) or the next one.
Foreign issuers that report on 6-K are listed separately because 6-K has no item codes.

Read-only, standard library only. Run on the Mac (the research container has no network):
    python3 fetch_earnings.py
Output, next to this file: data/earnings-8k.json and data/fetch-report.json
SEC asks every client to send a descriptive User-Agent with a contact address and to stay
under 10 requests per second; set SEC_USER_AGENT to override the default below.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / 'data'
AGENT = os.environ.get('SEC_USER_AGENT', 'Averra personal research admin@example.com')
SINCE, UNTIL = '2017-06-01', '2026-12-31'


def get(url, tries=5):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': AGENT, 'Accept-Encoding': 'identity'})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
            time.sleep(0.15)
            return data
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            wait = 2 ** attempt
        except Exception:
            wait = 2 ** attempt
        time.sleep(wait)
    raise RuntimeError('failed: ' + url)


def rows(block):
    keys = ('form', 'filingDate', 'acceptanceDateTime', 'items', 'accessionNumber', 'reportDate')
    n = len(block.get('form', []))
    return [{k: (block.get(k) or [''] * n)[i] for k in keys} for i in range(n)]


def main():
    OUT.mkdir(exist_ok=True)
    universe = json.loads((HERE / 'universe.json').read_text())
    result, report = {}, dict(agent=AGENT, started=time.strftime('%Y-%m-%dT%H:%M:%S'), missing=[], foreign_6k=[], counts={})
    ciks = sorted({u['cik'] for u in universe})
    for index, cik in enumerate(ciks, 1):
        sub = get(f'https://data.sec.gov/submissions/CIK{int(cik):010d}.json')
        if sub is None:
            report['missing'].append(cik)
            continue
        filings = rows(sub['filings']['recent'])
        for extra in sub['filings'].get('files', []):
            if extra.get('filingTo', '9999') >= SINCE:
                more = get('https://data.sec.gov/submissions/' + extra['name'])
                if more:
                    filings += rows(more)
        events, six_k = [], 0
        for f in filings:
            if not SINCE <= f['filingDate'] <= UNTIL:
                continue
            if f['form'] in ('8-K', '8-K/A') and '2.02' in (f['items'] or '').split(','):
                events.append(dict(filed=f['filingDate'], accepted=f['acceptanceDateTime'], form=f['form'],
                                   items=f['items'], accession=f['accessionNumber'], period=f['reportDate']))
            elif f['form'] == '6-K':
                six_k += 1
        events.sort(key=lambda e: e['accepted'])
        symbols = sorted({u['symbol'] for u in universe if u['cik'] == cik})
        result[cik] = dict(symbols=symbols, name=sub.get('name'), events=events)
        report['counts'][','.join(symbols)] = len(events)
        if not events and six_k:
            report['foreign_6k'].append(','.join(symbols))
        print(f'{index}/{len(ciks)} {",".join(symbols)}: {len(events)} earnings 8-K', flush=True)
    (OUT / 'earnings-8k.json').write_text(json.dumps(result, ensure_ascii=False, indent=1))
    report['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    (OUT / 'fetch-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print('done', len(result), 'companies; missing', report['missing'], '; 6-K only', report['foreign_6k'])


if __name__ == '__main__':
    sys.exit(main())
