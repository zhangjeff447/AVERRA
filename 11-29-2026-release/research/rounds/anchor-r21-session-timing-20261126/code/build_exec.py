"""R21：为研究回放生成各执行规则的成交价文件 {day:{figi:{o0930, o1000}}}（o1000 = 该规则的成交时点价格）。
用法：python3 build_exec.py <intraday 合并文件...>"""
import json, gzip, sys, numpy as np, pandas as pd
H = json.load(gzip.open('./research-workspace/r16/HISTORY-EXTENDED.json.gz'))
sched = {x['year']: {m['figi']: m['symbol'] for m in x['selected']} for x in H['frozen']['schedule']}
al = H['aliases']; P = H['prices']
I = pd.concat([pd.read_csv(f) for f in sys.argv[1:]]).drop_duplicates(['sym', 'day']).set_index(['sym', 'day'])
preds = pd.read_pickle('openmodel-preds.pkl') if len(sys.argv) else None
def sym_for(figi, day):
    names = [sched.get(day[:4], {}).get(figi)] + list(al.get(figi, []))
    for n in names:
        if n and (n.replace('.', '-'), day) in I.index: return n.replace('.', '-')
    return None
RULES = ['p0935', 'p0945', 'p1000', 'p1555', 'split3', 'ml']
out = {r: {} for r in RULES}; stats = {'rows': 0, 'mismatch_open': 0, 'no_intraday': 0}
for figi, px in P.items():
    for day in px['split']:
        if day < '2018-01-02': continue
        s = sym_for(figi, day)
        if not s: stats['no_intraday'] += 1; continue
        r = I.loc[(s, day)]
        if not (r.p0930 > 0): continue
        op = px['split'][day]['o']
        if abs(r.p0930/op - 1) > .005: stats['mismatch_open'] += 1; continue   # 同 R04：开盘价对不上的剔除
        stats['rows'] += 1
        for k in ('p0935', 'p0945', 'p1000', 'p1555'):
            if r[k] > 0: out[k].setdefault(day, {})[figi] = dict(o0930=r.p0930, o1000=r[k])
        if r.p0945 > 0 and r.p1200 > 0 and r.p1530 > 0:
            out['split3'].setdefault(day, {})[figi] = dict(o0930=r.p0930, o1000=float(np.mean([r.p0945, r.p1200, r.p1530])))
for k, v in out.items():
    if k != 'ml': json.dump(v, open(f'exec-{k}.json', 'w'))
json.dump(stats, open('exec-stats.json', 'w')); print(stats)
# 与 R04 采集的 10:00 价格对照
R4 = json.load(open('./research-workspace/r16/exec-1000.json'))
diff = []
for day, m in R4.items():
    for figi, x in m.items():
        y = out['p1000'].get(day, {}).get(figi)
        if y and x.get('o1000') and x.get('o0930'): diff.append(abs((y['o1000']/y['o0930'])/(x['o1000']/x['o0930']) - 1)*1e4)
diff = np.array(diff); print('与 R04 的 10:00/开盘比值对照：', len(diff), '个标的日，差异中位数', round(float(np.median(diff)), 2), 'bp，>5bp 的比例', round(float((diff > 5).mean()), 3))
