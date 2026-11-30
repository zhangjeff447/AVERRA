"""R04 窗口对比采集（在用户 Mac 上运行，需要外网）。
对冻结名单里每只股票（按 FIGI 和历史代码），取 Alpaca SIP 5 分钟原始价 K 线，只保留 09:30–10:00 的 7 根开盘价。
不导入交易客户端，不打印、不保存密钥。可重复运行，已完成的 FIGI 会跳过。

用法：
  python3 collect_5min.py --env /路径/averra-stock-agent/.env
  或先设置环境变量 ALPACA_API_KEY、ALPACA_API_SECRET 再运行 python3 collect_5min.py
"""
import argparse, gzip, json, os, time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
OUT = HERE/'data'/'alpaca-5min'
KEEP = ('09:30','09:35','09:40','09:45','09:50','09:55','10:00')
ET = ZoneInfo('America/New_York')
URL = 'https://data.alpaca.markets/v2/stocks/bars'

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None

def credentials(env):
    vals = {}
    if env:
        for line in Path(env).expanduser().read_text().splitlines():
            k, sep, v = line.partition('=')
            if k.strip() in ('ALPACA_API_KEY', 'ALPACA_API_SECRET') and sep:
                vals[k.strip()] = v.strip().strip('"\'')
    for k in ('ALPACA_API_KEY', 'ALPACA_API_SECRET'):
        vals.setdefault(k, os.environ.get(k, ''))
    if not all(vals.values()):
        raise SystemExit('缺少 ALPACA_API_KEY / ALPACA_API_SECRET')
    return {'APCA-API-KEY-ID': vals['ALPACA_API_KEY'], 'APCA-API-SECRET-KEY': vals['ALPACA_API_SECRET']}

def fetch(opener, headers, symbol, start, end):
    params = dict(symbols=symbol, timeframe='5Min', feed='sip', adjustment='raw', start=start, end=end,
                  limit=10000, sort='asc')
    keep, seen = {}, set()
    while True:
        for attempt in range(4):
            try:
                time.sleep(.35)
                with opener.open(Request(URL+'?'+urlencode(params), headers=headers), timeout=30) as r:
                    data = json.load(r)
                break
            except HTTPError as e:
                if e.code not in (429, 500, 502, 503, 504) or attempt == 3: raise
            except (URLError, TimeoutError):
                if attempt == 3: raise
            time.sleep(2 + 3*attempt)
        for b in (data.get('bars') or {}).get(symbol, []):
            t = datetime.fromisoformat(b['t'].replace('Z', '+00:00')).astimezone(ET)
            hm = t.strftime('%H:%M')
            if hm in KEEP:
                keep.setdefault(t.date().isoformat(), {})['o'+hm.replace(':', '')] = b['o']
        token = data.get('next_page_token')
        if not token: return keep
        if token in seen: raise ValueError('repeated_page')
        seen.add(token); params['page_token'] = token

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--env'); args = ap.parse_args()
    headers = credentials(args.env); opener = build_opener(NoRedirect())
    h = json.load(gzip.open(HERE/'data'/'HISTORY-EXTENDED.json.gz', 'rt'))
    years = {}
    for cohort in h['frozen']['schedule']:
        for m in cohort['selected']:
            years.setdefault(m['figi'], set()).add(int(cohort['year']))
    OUT.mkdir(parents=True, exist_ok=True)
    done = failed = 0
    for figi in sorted(years):
        path = OUT/f'{figi}.json'
        if path.exists(): done += 1; continue
        start = f'{min(years[figi])}-01-01T00:00:00Z'
        end = min(f'{max(years[figi])+1}-12-31T23:59:59Z', '2026-10-31T00:00:00Z')  # 回测只到 2026-10-30，避开近期 SIP 限制
        merged, log = {}, []
        for name in h['aliases'][figi]:
            try:
                got = fetch(opener, headers, name, start, end)
                log.append(dict(symbol=name, days=len(got)))
                for d, v in got.items():
                    if d not in merged: merged[d] = {**v, 'symbol': name}
                    else: merged[d].update(v)
            except HTTPError as e:
                log.append(dict(symbol=name, http=e.code))
        bad = [x for x in log if x.get('http') not in (None, 400, 404, 422)]
        if bad:
            failed += 1; print(f'{figi} 请求失败 {bad}，未写文件，重跑会重试', flush=True); continue
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(figi=figi, start=start, end=end, requests=log, days=merged), separators=(',', ':')))
        tmp.replace(path); done += 1
        if not merged: failed += 1
        print(f'{done}/{len(years)} {figi} {log}', flush=True)
    print(f'完成 {done} 个 FIGI，无数据 {failed} 个。下一步：python3 run_windows.py')

if __name__ == '__main__':
    main()
