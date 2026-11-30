"""R12 补充：用 Robinhood 官方 MCP 只读取 QQQ、SMH、SPY、VOO 自 2000 年以来的日线（原始价 + 分红拆股复权价），
写入 data/rh-daily.json。只开放 get_equity_historicals。每个标的分两段请求（单次上限约 5,000 根日线）。
用法：/usr/bin/python3 -B fetch_daily.py"""
import json
from pathlib import Path
from rh_readonly import ReadOnlyMCP
HERE = Path(__file__).resolve().parent
mcp = ReadOnlyMCP(('get_equity_historicals',))
SEGMENTS = (('2000-01-01', '2013-06-30'), ('2013-07-01', None))
out = {}
for adj in ('none', 'all'):
    for start, end in SEGMENTS:
        args = dict(symbols=['QQQ', 'SMH', 'SPY', 'VOO'], start_time=start, interval='day', bounds='regular', adjustment_type=adj)
        if end: args['end_time'] = end
        res = mcp.call('get_equity_historicals', args)
        for r in (res.get('data', res).get('results') or []):
            for b in r.get('bars') or []:
                if b.get('interpolated'): continue
                day = b['begins_at'][:10]
                out.setdefault(r['symbol'], {}).setdefault(day, {})
                key = 'raw' if adj == 'none' else 'adj'
                out[r['symbol']][day][key] = dict(o=float(b['open_price']), c=float(b['close_price']))
(HERE/'data'/'rh-daily.json').write_text(json.dumps(out, separators=(',', ':')))
for s, v in sorted(out.items()):
    days = sorted(d for d, x in v.items() if 'raw' in x and 'adj' in x)
    print(f'{s}: {len(days)} 天，{days[0] if days else "-"} 至 {days[-1] if days else "-"}')
print('已写入 data/rh-daily.json，下一步：/usr/bin/python3 -B rolling.py')
