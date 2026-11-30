"""R21 逐笔：历史实盘回放的每笔成交，在各时点成交相对 10:00 的成本（bp，正=更差）。"""
import json, gzip, numpy as np, pandas as pd
H = json.load(gzip.open('./research-workspace/r16/HISTORY-EXTENDED.json.gz'))
sched = {x['year']: {m['figi']: m['symbol'] for m in x['selected']} for x in H['frozen']['schedule']}
al = H['aliases']
I = pd.concat([pd.read_csv('intraday-sp500.csv.gz'), pd.read_csv('intraday-extra.csv.gz')]).drop_duplicates(['sym','day']).set_index(['sym', 'day'])
T = ['p0930', 'p0935', 'p0940', 'p0945', 'p1000', 'p1030', 'p1100', 'p1200', 'p1400', 'p1530', 'p1555', 'close']
EXTRA = dict(p0930=10, p0935=5, p0940=3.5, p0945=2)   # 预注册：09:40 取 09:35 与 09:45 之间
fills = json.load(open('./research-workspace/r16/replay-full-1000-RESULT.json'))['cases']['10']['fills']
rows = []
for f in fills:
    names = {sched.get(f['day'][:4], {}).get(f['figi'])} | set(al.get(f['figi'], []))
    hit = None
    for n in names:
        if n and (n.replace('.', '-'), f['day']) in I.index: hit = n.replace('.', '-'); break
    if not hit: rows.append(dict(day=f['day'], side=f['side'], sym=None)); continue
    r = I.loc[(hit, f['day'])]
    if not (r.p1000 > 0): rows.append(dict(day=f['day'], side=f['side'], sym=hit)); continue
    d = dict(day=f['day'], side=f['side'], sym=hit, notional=f['notional'])
    for t in T:
        if r[t] > 0:
            raw = (r[t]/r.p1000 - 1)*1e4
            d[t] = (raw if f['side'] == 'BUY' else -raw)
    d['split3'] = None
    if all(r[t] > 0 for t in ('p0945', 'p1200', 'p1530')):
        raw = (np.mean([r.p0945, r.p1200, r.p1530])/r.p1000 - 1)*1e4; d['split3'] = raw if f['side'] == 'BUY' else -raw
    rows.append(d)
D = pd.DataFrame(rows); D['period'] = np.where(D.day < '2023-01-01', 'dev', 'hold')
print('有价格的成交', D.p1000.notna().sum() if 'p1000' in D else D[T[0]].notna().sum(), '/', len(D))
cols = T + ['split3']
def table(extra_mult):
    out = {}
    for (side, per), g in D[D.sym.notna() & D.p0930.notna()].groupby(['side', 'period']):
        o = {}
        for c in cols:
            x = g[c].dropna().astype(float) + extra_mult*EXTRA.get(c, 0)
            o[c] = (round(x.mean(), 2), round(x.median(), 2), round(float((x < 0).mean()), 2), len(x))
        out[f'{side}|{per}'] = o
    return out
res = dict(base=table(1), double=table(2), raw=table(0))
json.dump(res, open('trades-cost.json', 'w'), ensure_ascii=False, indent=1)
for k, o in res['base'].items():
    print(k, 'n=', o['p1000'][3]); print('   ', {c: o[c][0] for c in cols})
D.to_csv('trades.csv', index=False)
