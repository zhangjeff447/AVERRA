import json, sys, time, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r24'); sys.path.insert(0, './research-workspace/r16')
from r24 import run, P, CAL, IDX, DAYS, metrics
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
SYM = {}
D = json.load(__import__('gzip').open('HISTORY-EXTENDED.json.gz'))
for x in D['frozen']['schedule']:
    for m in x['selected']: SYM[m['figi']] = m['symbol']
# ---------- A. 描述性 ----------
base = run(probe=True)
ev = [e for e in base['events'] if e[1] == 'PROBE']
rows = []
def fwd(f, d0, k):
    j = IDX[d0]; h = P[f]['split']
    if j + k >= len(CAL) or d0 not in h or CAL[j+k-1] not in h: return None
    return h[CAL[j+k-1]]['c']/h[d0]['o'] - 1
for day, _, f, r1, reason in ev:
    later = [e for e in base['events'] if e[1] == 'MA200' and e[2] == f and IDX[day] <= IDX[e[0]] <= IDX[day]+20]
    rows.append(dict(day=day, sym=SYM.get(f, f), drop=round(r1*100, 1), f1=fwd(f, day, 1), f5=fwd(f, day, 5), f20=fwd(f, day, 20),
                     ma200_within20=bool(later)))
A = pd.DataFrame(rows)
allf = []
for day, row in base['curve'].iterrows():
    if not '2018-02-01' <= day <= '2026-09-30': continue
    for f in row.held:
        v = fwd(f, day, 20)
        if v is not None: allf.append(v)
print('事件数(≤-10%)', len(A), ' ≤-15%:', int((A['drop'] <= -15).sum()))
for k in ('f1', 'f5', 'f20'):
    s = A[k].dropna(); print(k, '均值', round(s.mean()*100, 2), '中位', round(s.median()*100, 2), '上涨比例', round((s > 0).mean()*100, 1))
print('全部持仓日 20日前瞻 均值', round(np.mean(allf)*100, 2), '中位', round(np.median(allf)*100, 2), '上涨比例', round(np.mean(np.array(allf) > 0)*100, 1))
print('20日内被MA200卖出比例', round(A.ma200_within20.mean()*100, 1))
print(A.sort_values('drop').head(15).to_string())
nv = [e for e in ev if SYM.get(e[2]) == 'NVDA']; print('NVDA 事件', nv)
held_nv = [d for d, r in base['curve'].iterrows() if any(SYM.get(f) == 'NVDA' for f in r.held) and '2025-01-01' <= d <= '2025-02-28']
print('2025-01/02 持有NVDA的日子', held_nv[:3], len(held_nv))
A.to_csv('./research-workspace/r24/A-crash-events.csv', index=False)
# ---------- B. 候选 ----------
RULES = {'实盘现行': {},
 'B1 CRASH10(主)': dict(crash=.10), 'B1 8%': dict(crash=.08), 'B1 12%': dict(crash=.12), 'B1 15%': dict(crash=.15),
 'B2 MA50 1日': dict(ma50=1), 'B2 MA50 2日': dict(ma50=2),
 'B3 补位': dict(refill=True), 'B1+B3 CRASH10+补位': dict(crash=.10, refill=True),
 'B4 N=8(主)': dict(n=8), 'B4 N=7': dict(n=7), 'B4 N=10': dict(n=10),
 'B5 每周复核': dict(weekly=10)}
res = {}
for name, R in RULES.items():
    t = time.time(); out = {}
    for bps in (10, 50):
        rs = []
        for seed in range(6):
            r = run(R, bps=bps, noise_bp=10, seed=seed)
            m = {p: metrics(r['curve'], *se) for p, se in PER.items()}
            m['n_exit'] = sum(1 for e in r['events'] if e[1] in ('CRASH', 'MA50', 'WK_DROP'))
            m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
            rs.append(m)
        out[bps] = rs
    res[name] = out
    md = lambda p, k, b=10: float(np.median([x[p][k] for x in out[b]]))
    print(name, {p: (md(p, 'CAGR_pct'), md(p, 'maxDD_pct'), md(p, 'Calmar')) for p in PER}, '触发', int(np.median([x['n_exit'] for x in out[10]])),
          '暂停', int(np.median([x['pauses'] for x in out[10]])), round(time.time()-t), 's', flush=True)
json.dump(res, open('./research-workspace/r24/r24-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
