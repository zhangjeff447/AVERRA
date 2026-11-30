"""Build Anchor's annual frozen roster (only market-data GETs; no broker, no orders).

Method = the one that produced frozen-2026-roster.json (work/quant-long-universe-exposure-20261120/data.py
+ work/quant-dynamic-universe-20261120/fetch_dynamic.py):
  1. Massive reference tickers on the cutoff date: US common stocks (type=CS), active, primary exchange
     XNYS/XNAS/XASE, USD.
  2. Alpaca SIP daily raw bars as of the cutoff; need ≥20 bars with the last one on the cutoff.
  3. Price ≥ $3, 20-day average dollar volume ≥ $2M; rank by 20-day dollar volume; take the top 100.

Usage (project root, Mac, needs network):
  production/etf-return-first/.venv/bin/python3 -B work/anchor-annual-universe-20261128/build_roster.py --year 2026 --check
      → rebuilds 2026 from the 2025-12-31 cutoff and compares with the live frozen-2026-roster.json (validation).
  production/etf-return-first/.venv/bin/python3 -B work/anchor-annual-universe-20261128/build_roster.py --year 2027
      → after the 2026-12-31 close: writes work/anchor-annual-universe-20261128/frozen-2027-roster.json
Secrets are read from averra-stock-agent/.env and never printed or saved.
"""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, build_opener

import exchange_calendars

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LIVE = HERE.parent / 'quant-anchor-live-20261124'

EVIDENCE = Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-annual-universe')


def env_key(name):
    for line in (ROOT / 'averra-stock-agent/.env').read_text().splitlines():
        k, sep, v = line.partition('=')
        if k == name and sep:
            return v.strip().strip('"\'')
    raise ValueError('missing_key:' + name)


def sanitize(url):
    p = urlsplit(url)
    if p.scheme != 'https' or p.hostname != 'api.massive.com' or p.username or p.password:
        raise ValueError('unexpected_reference_host')
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode([(k, v) for k, v in parse_qsl(p.query) if k.lower() != 'apikey']), ''))


def rank_snapshot(snapshot, bars):
    """Identical to quant-dynamic-universe-20261120/fetch_dynamic.rank_snapshot."""
    ranked = []; rejected = {}
    for symbol, info in snapshot['symbols'].items():
        rows = sorted(bars.get(symbol, []), key=lambda r: r['t'])
        if not info.get('share_class_figi'): rejected[symbol] = 'MISSING_SHARE_CLASS_FIGI'; continue
        if len(rows) < 20 or rows[-1]['t'][:10] != snapshot['date']:
            rejected[symbol] = 'INSUFFICIENT_PRIOR_BARS'; continue
        rows = rows[-20:]
        if any(not all(math.isfinite(r[k]) and r[k] > 0 for k in ('o', 'h', 'l', 'c', 'v')) for r in rows):
            rejected[symbol] = 'INVALID_PRIOR_BAR'; continue
        if rows[-1]['c'] < 3: rejected[symbol] = 'PRICE_BELOW3'; continue
        adv = sum(r['c'] * r['v'] for r in rows) / 20
        if adv < 2e6: rejected[symbol] = 'ADV_BELOW2M'; continue
        ranked.append(dict(symbol=symbol, figi=info['share_class_figi'], cik=info.get('cik'), adv20=adv,
                           known_through=snapshot['date']))
    ranked.sort(key=lambda x: (-x['adv20'], x['symbol']))
    return ranked, rejected


def roster_text(year, cutoff, selected):
    return json.dumps(dict(year=year, selection_cutoff=cutoff, selected=selected), indent=2, sort_keys=True) + '\n'


def validate_roster(text, year):
    """Shape checks shared with add_roster.py."""
    d = json.loads(text)
    cal = exchange_calendars.get_calendar('XNYS')
    cutoff = cal.date_to_session(f'{int(year) - 1}-12-31', direction='previous').date().isoformat()
    sel = d['selected']
    if set(d) != {'year', 'selection_cutoff', 'selected'} or d['year'] != year or d['selection_cutoff'] != cutoff:
        raise ValueError('roster_header_invalid')
    if len(sel) != 100 or len({r['figi'] for r in sel}) != 100 or len({r['symbol'] for r in sel}) != 100:
        raise ValueError('roster_must_have_100_unique_members')
    for r in sel:
        if set(r) != {'adv20', 'cik', 'figi', 'known_through', 'symbol'} or r['known_through'] != cutoff or not r['figi']:
            raise ValueError('roster_member_invalid:' + str(r.get('symbol')))
        if not (r['adv20'] >= 2e6):
            raise ValueError('roster_member_adv_invalid:' + r['symbol'])
    if [r['adv20'] for r in sel] != sorted((r['adv20'] for r in sel), reverse=True):
        raise ValueError('roster_not_ranked')
    if text != roster_text(year, cutoff, sel):
        raise ValueError('roster_not_canonical_json')
    return d


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--year', required=True); ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT / 'work/quant-minute-expansion-20261120'))
    from fetch import NoRedirect, credentials
    year = a.year
    cal = exchange_calendars.get_calendar('XNYS')
    cutoff = cal.date_to_session(f'{int(year) - 1}-12-31', direction='previous').date().isoformat()
    if date.today() <= date.fromisoformat(cutoff):
        raise SystemExit(f'cutoff {cutoff} has not closed yet; run after the close')
    evidence = EVIDENCE / year / datetime.now().strftime('%Y%m%d-%H%M%S')
    evidence.mkdir(parents=True)
    def keep(name, raw):
        path = evidence / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw)

    # 1) Massive reference snapshot
    key = env_key('MASSIVE_API_KEY')
    opener = build_opener(NoRedirect()); last = [0.]; calls = [0]
    def massive(url, name):
        time.sleep(max(0, 13 - (time.monotonic() - last[0]))); last[0] = time.monotonic()
        calls[0] += 1
        if calls[0] > 40: raise ValueError('reference_request_cap')
        with opener.open(Request(sanitize(url), headers={'Authorization': 'Bearer ' + key}), timeout=40) as r:
            raw = r.read(12_000_001)
        if len(raw) > 12_000_000: raise ValueError('reference_too_large')
        body = json.loads(raw)
        if body.get('next_url'): body['next_url'] = sanitize(body['next_url'])
        keep(name, json.dumps(body).encode()); return body
    url = 'https://api.massive.com/v3/reference/tickers?' + urlencode(dict(market='stocks', locale='us', type='CS', active='true',
                                                                          date=cutoff, limit=1000, sort='ticker', order='asc'))
    names, seen, pages = {}, set(), 0
    while url:
        if pages >= 15 or url in seen: raise ValueError('reference_page_cap_or_loop')
        seen.add(url); body = massive(url, f'universe/{pages:02d}.json'); pages += 1
        for row in body['results']:
            if row['ticker'] in names: raise ValueError('duplicate_symbol_within_snapshot')
            names[row['ticker']] = row
        url = body.get('next_url')
        print(json.dumps(dict(stage='reference', pages=pages, rows=len(names))), flush=True)
    eligible = {s: r for s, r in names.items() if r.get('primary_exchange') in {'XNYS', 'XNAS', 'XASE'} and r.get('currency_name', '').lower() == 'usd'}
    snapshot = dict(date=cutoff, symbols=eligible)

    # 2) Alpaca raw daily bars as of the cutoff
    auth = credentials()
    headers = {'APCA-API-KEY-ID': auth['ALPACA_API_KEY'], 'APCA-API-SECRET-KEY': auth['ALPACA_API_SECRET']}
    del auth
    start = (date.fromisoformat(cutoff) - timedelta(days=45)).isoformat() + 'T00:00:00Z'
    end = (date.fromisoformat(cutoff) + timedelta(days=1)).isoformat() + 'T00:00:00Z'
    allbars = defaultdict(list); symbols = sorted(eligible); alp = [0.]
    for batch, j in enumerate(range(0, len(symbols), 120)):
        chunk = symbols[j:j + 120]; token = None; seen_t = set()
        for n in range(150):
            params = dict(symbols=','.join(chunk), start=start, end=end, timeframe='1Day', adjustment='raw',
                          asof=cutoff, feed='sip', limit=10000, sort='asc')
            if token: params['page_token'] = token
            time.sleep(max(0., .35 - (time.monotonic() - alp[0]))); alp[0] = time.monotonic()
            with opener.open(Request('https://data.alpaca.markets/v2/stocks/bars?' + urlencode(params), headers=headers), timeout=30) as r:
                raw = r.read(12_000_001)
            if len(raw) > 12_000_000: raise ValueError('bars_too_large')
            body = json.loads(raw); keep(f'bars/{batch:03d}-{n:03d}.json', raw)
            for s, rows in (body.get('bars') or {}).items():
                if s not in chunk: raise ValueError('unexpected_symbol')
                allbars[s].extend(rows)
            token = body.get('next_page_token')
            if not token: break
            if token in seen_t: raise ValueError('pagination_loop')
            seen_t.add(token)
        else:
            raise ValueError('pagination_budget')
        if batch % 8 == 0:
            print(json.dumps(dict(stage='bars', checked=min(j + 120, len(symbols)), total=len(symbols))), flush=True)

    ranked, rejected = rank_snapshot(snapshot, allbars)
    selected = ranked[:100]
    if len(selected) != 100: raise ValueError('insufficient_annual_universe')
    text = roster_text(year, cutoff, selected)
    validate_roster(text, year)
    summary = dict(year=year, cutoff=cutoff, reference_rows=len(names), eligible=len(eligible), qualified=len(ranked),
                   rejected_counts={k: sum(v == k for v in rejected.values()) for k in set(rejected.values())},
                   sha256=sha256(text.encode()).hexdigest(), evidence=str(evidence))
    keep('SUMMARY.json', json.dumps(summary, indent=2).encode()); keep(f'frozen-{year}-roster.json', text.encode())
    if a.check:
        live = json.loads((LIVE / f'frozen-{year}-roster.json').read_text())['selected']
        same_order = [r['symbol'] for r in selected] == [r['symbol'] for r in live]
        same_set = {r['figi'] for r in selected} == {r['figi'] for r in live}
        adv_diff = max(abs(a_['adv20'] / b_['adv20'] - 1) for a_, b_ in zip(selected, live)) if same_order else None
        check = dict(same_members=same_set, same_order=same_order, max_adv20_relative_diff=adv_diff,
                     only_in_rebuild=sorted({r['symbol'] for r in selected} - {r['symbol'] for r in live}),
                     only_in_live=sorted({r['symbol'] for r in live} - {r['symbol'] for r in selected}),
                     identical_file=text == (LIVE / f'frozen-{year}-roster.json').read_text())
        keep('CHECK.json', json.dumps(check, indent=2).encode())
        (HERE / f'check-{year}.json').write_text(json.dumps(dict(summary, check=check), indent=2))
        print(json.dumps(check, indent=2))
    else:
        (HERE / f'frozen-{year}-roster.json').write_text(text)
        (HERE / f'build-{year}.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
