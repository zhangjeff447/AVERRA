"""R11-D：同入金、同划出的 QQQ 对照。量化账户每笔入金当日按 QQQ 开盘买入（含分红再投资，用 Adj Close 比例），
每笔划出（sweep）当日按收盘卖出等额；与量化账户同日期估值。"""
import csv, json, sys
from pathlib import Path
from common import run, HERE
rows = {r['Date']: r for r in csv.DictReader(open(HERE/'data'/'QQQ.csv'))}
def adj(d, col): r = rows[d]; return float(r[col]) * float(r['Adj Close']) / float(r['Close'])
out = {}
for name, path, extra in (('10:00 冻结10%', '/tmp/r11-base', ()),):
    res = run(path, extra=extra)
    for c in ('10', '50'):
        curve = res['cases'][c]['curve']; sh = 0.; peak = 0.; unit = 1.; prev = 0.; dd = 0.
        for x in curve:
            d = x['day']
            if x['deposit']: sh += x['deposit'] * (1 - int(c)/1e4) / adj(d, 'Open')
            if x['sweep']: sh -= x['sweep'] / adj(d, 'Close')
            v = sh * adj(d, 'Close')
            base = prev + x['deposit']
            if base > 0: unit *= (v + x['sweep']) / base
            prev = v; peak = max(peak, unit); dd = max(dd, 1 - unit/peak)
        out[c] = dict(quant_final=round(curve[-1]['nav'], 2), qqq_final=round(v, 2), qqq_max_dd=round(dd, 4),
                      deposits=round(sum(x['deposit'] for x in curve), 2), sweeps=round(sum(x['sweep'] for x in curve), 2))
(HERE/'qqq-benchmark.json').write_text(json.dumps(out, indent=1, ensure_ascii=False))
print(json.dumps(out, indent=1, ensure_ascii=False))
