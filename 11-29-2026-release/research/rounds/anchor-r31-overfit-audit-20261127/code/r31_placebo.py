import sys, json, time, numpy as np
sys.path.insert(0, './research-workspace/r31'); sys.path.insert(0, './research-workspace/r16')
import r31sim as r24
from r31sim import run, metrics, ranked, live_vectors
from signals import issuer_unique
import pandas as pd
ALL = ('2018-01-02', '2026-10-30'); ORIG = r24.select
import math
def vol_scale_robust(day, figis, weights):
    off = r24.IDX[day]; hist = r24.CAL[max(0, off-64):off]
    if not figis: return 0.
    s = pd.DataFrame({f: [r24.P[f]['split'].get(d, {}).get('c', np.nan) for d in hist] for f in figis}).ffill().pct_change().iloc[1:].fillna(0)
    w = np.array(weights); vol = math.sqrt(max(0, float(w @ (s.cov()*252).to_numpy() @ w)))
    return min(1., .25/vol) if vol else 1.
r24.vol_scale = vol_scale_robust
def rand_select(pool, seed):
    rng = np.random.default_rng(seed); cache = {}
    def s(day, n=5):
        if day not in cache:
            if pool == 'eligible': cand = [v['figi'] for v in ranked(day)]
            else: cand = [v['figi'] for v in issuer_unique(sorted([v for v in live_vectors(day) if v['features']], key=lambda r: r['figi']))]
            pick = list(rng.choice(cand, size=min(n, len(cand)), replace=False)) if cand else []
            cache[day] = [(f, min(1/n, 1/len(pick))) for f in pick]
        return cache[day]
    return s
def cagr(r):
    m = metrics(r['curve'], *ALL); return m['CAGR_pct'], m['maxDD_pct'], m['Calmar']
out = {'live': cagr(run())}
print('实盘复刻', out['live'], flush=True)
which, n0, n1 = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
res = []
t = time.time()
for seed in range(n0, n1):
    r24.select = rand_select(which, seed); res.append(cagr(run()))
r24.select = ORIG
json.dump(res, open(f'./research-workspace/r31/placebo-{which}-{n0}-{n1}.json', 'w'))
print(which, n0, n1, round(time.time()-t), 's', 'CAGR 中位', np.median([x[0] for x in res]))
