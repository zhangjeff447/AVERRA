"""R33 第二阶段数据：Alpaca 期权日线（只读，2024-02 起）。在 Mac 上由 Codex 运行，可中断后续跑。

用法（项目根目录）：
  production/etf-return-first/.venv/bin/python3 -B work/anchor-r33-option-bars-20261128/collect_bars.py --underlying QQQ
只调用 Alpaca 行情和合约目录（只读）；不下单；不打印、不保存密钥。
输出：<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-r33-long-options-20261128/data/<标的>/
"""
import argparse, gzip, json, sys
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'opening-expanded-evaluation-20261123'))
from collect_open_minutes import study  # noqa: E402  (credentials(), paced(), NoRedirect, ET)

OUT = Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-r33-long-options-20261128/data')
CATALOG = 'https://paper-api.alpaca.markets/v2/options/contracts'
OPTION_BARS = 'https://data.alpaca.markets/v1beta1/options/bars'
STOCK_BARS = 'https://data.alpaca.markets/v2/stocks/bars'
LOOKBACK = 75          # 每个到期日下载到期前 75 个日历日的日线（覆盖 4/30/60 天三档）
BAND = (0.80, 1.20)    # 行权价相对这段时间标的最低/最高收盘的范围


def pages(url, params, headers):
    params = dict(params); seen = set(); opener = build_opener(study.NoRedirect())
    while True:
        for attempt in range(4):
            try:
                study.paced()
                with opener.open(Request(url + '?' + urlencode(params), headers=headers), timeout=40) as reply:
                    payload = json.load(reply)
                break
            except HTTPError as error:
                if error.code not in (429, 500, 502, 503, 504) or attempt == 3:
                    raise
            except (URLError, TimeoutError):
                if attempt == 3:
                    raise
            sleep(2 + 3 * attempt)
        yield payload
        token = payload.get('next_page_token')
        if not token:
            return
        if token in seen:
            raise ValueError('repeated_page_token')
        seen.add(token); params['page_token'] = token


def write_gz(path, value):
    tmp = path.with_suffix('.tmp')
    with gzip.open(tmp, 'wt') as f:
        json.dump(value, f, separators=(',', ':'))
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--underlying', default='QQQ')
    ap.add_argument('--start', default='2024-02-05'); a = ap.parse_args()
    auth = study.credentials()
    headers = {'APCA-API-KEY-ID': auth['ALPACA_API_KEY'], 'APCA-API-SECRET-KEY': auth['ALPACA_API_SECRET']}
    del auth
    u = a.underlying; root = OUT / u; root.mkdir(parents=True, exist_ok=True)
    today = datetime.now(study.ET).date()
    end = today - timedelta(days=1)   # 只取已完成交易日（订阅不含最近 SIP）

    # 1) 标的日线（官方日线收盘）
    under = []
    for p in pages(STOCK_BARS, dict(symbols=u, timeframe='1Day', start=(date.fromisoformat(a.start) - timedelta(days=90)).isoformat(),
                                     end=end.isoformat(), adjustment='raw', feed='sip', limit=10000), headers):
        under += (p.get('bars') or {}).get(u, [])
    write_gz(root / 'underlying.json.gz', under)
    close = {b['t'][:10]: b['c'] for b in under}

    # 2) 合约目录（到期 + 未到期）
    contracts = []
    for status in ('inactive', 'active'):
        for p in pages(CATALOG, dict(underlying_symbols=u, status=status, expiration_date_gte=a.start,
                                     expiration_date_lte=(today + timedelta(days=70)).isoformat(), limit=10000), headers):
            contracts += [c for c in p.get('option_contracts') or [] if c['underlying_symbol'] == u and str(c['size']) == '100']
    write_gz(root / 'contracts.json.gz', contracts)

    # 3) 每周最后一个到期日（通常周五）
    by_exp = {}
    for c in contracts:
        by_exp.setdefault(c['expiration_date'], []).append(c)
    weeks = {}
    for e in sorted(by_exp):
        weeks[date.fromisoformat(e).isocalendar()[:2]] = e
    expiries = sorted(weeks.values())
    done = 0
    for e in expiries:
        path = root / f'{e}.json.gz'
        if path.exists():
            done += 1; continue
        first = date.fromisoformat(e) - timedelta(days=LOOKBACK)
        window = [v for d, v in close.items() if first.isoformat() <= d <= e]
        if not window:
            continue
        lo, hi = min(window) * BAND[0], max(window) * BAND[1]
        symbols = sorted(c['symbol'] for c in by_exp[e] if lo <= float(c['strike_price']) <= hi)
        bars = {}
        stop = min(date.fromisoformat(e), end)
        for k in range(0, len(symbols), 100):
            chunk = symbols[k:k + 100]
            for p in pages(OPTION_BARS, dict(symbols=','.join(chunk), timeframe='1Day', start=first.isoformat(),
                                             end=stop.isoformat(), limit=10000), headers):
                for s, rows in (p.get('bars') or {}).items():
                    bars.setdefault(s, []).extend(rows)
        meta = {c['symbol']: dict(strike=c['strike_price'], type=c['type'], expiration=e) for c in by_exp[e] if c['symbol'] in bars}
        write_gz(path, dict(expiration=e, requested=len(symbols), contracts=meta, bars=bars))
        done += 1
        print(f'{e}: requested {len(symbols)}, with bars {len(bars)} ({done}/{len(expiries)})', flush=True)

    files = sorted(root.glob('*.json.gz'))
    manifest = {f.name: sha256(f.read_bytes()).hexdigest() for f in files}
    (root / 'manifest.json').write_text(json.dumps(dict(underlying=u, start=a.start, end=end.isoformat(),
                                                        expiries=len(expiries), files=manifest), indent=1))
    print(f'DONE {u}: {len(files)} files, expiries {len(expiries)}')


if __name__ == '__main__':
    main()
