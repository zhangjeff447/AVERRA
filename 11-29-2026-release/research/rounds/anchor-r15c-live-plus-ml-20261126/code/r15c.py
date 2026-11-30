import json, numpy as np, pandas as pd
import risk_sim
from risk_sim import run_risk
from sim import metrics, live_vectors, CAL, IDX
from signals import issuer_unique
P = pd.concat([pd.read_csv(f'./research-workspace/r15b/preds-{p}.csv.gz') for p in ('dev', 'hold')])
P['rk'] = P.groupby('day')['p_M2'].rank(pct=True)
PROB = {(r.day, r.sym): (r.p_M2, r.rk) for r in P.itertuples()}
orig = risk_sim.gate_select
def elig(day):
    return issuer_unique(sorted([v for v in live_vectors(day) if v['features'].get('eligible')],
                                key=lambda r: (-r['features']['score'], r['figi'])))
def x1(day, gate):
    prior = CAL[IDX[day]-1]; el = elig(day)
    if not any((prior, v['symbol']) in PROB for v in el): return orig(day, 'G0')
    el = sorted(el, key=lambda v: (-(PROB.get((prior, v['symbol']), (None, .5))[1]), v['figi']))[:5]
    w = min(.2, 1/len(el)) if el else 0
    return [(v['figi'], w) for v in el]
def x2(day, gate):
    prior = CAL[IDX[day]-1]; out = []
    sym = {v['figi']: v['symbol'] for v in live_vectors(day)}
    for f, w in orig(day, 'G0'):
        rk = PROB.get((prior, sym[f]), (None, .5))[1]
        out.append((f, w*(0. if rk < .2 else .5 if rk < .5 else 1.)))
    return out
PER = dict(dev=('2020-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
CFG = {'L20 实盘现行': (orig, 20), 'X1 模型重排': (x1, 20), 'X2 元标签仓位': (x2, 20), 'L30 冷却30天': (orig, 30), 'X3 元标签+冷却30': (x2, 30)}
res = {}; cover = []
for name, (fn, cool) in CFG.items():
    risk_sim.gate_select = fn; out = {}
    for bps in (10, 50):
        rows = []
        for seed in range(6):
            r = run_risk(bps=bps, noise_bp=10, seed=seed, cool=cool)
            m = {p: metrics(r['curve'], *se) for p, se in PER.items()}; m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE'); rows.append(m)
        out[bps] = rows
    res[name] = out
    md = lambda rows, p, k: float(np.median([x[p][k] for x in rows]))
    print(name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar'), md(out[10], p, 'avg_invested')) for p in PER},
          '50bp', {p: (md(out[50], p, 'CAGR_pct'), md(out[50], p, 'maxDD_pct')) for p in PER}, flush=True)
risk_sim.gate_select = orig
# 覆盖率：实盘每月 5 只里有模型概率的比例
from sim import MONTH_FIRST
n = k = 0
for d in sorted(MONTH_FIRST):
    if d < '2020-01-01': continue
    prior = CAL[IDX[d]-1]; sym = {v['figi']: v['symbol'] for v in live_vectors(d)}
    for f, _ in orig(d, 'G0'): n += 1; k += (prior, sym[f]) in PROB
print('实盘月度选股中有模型概率的比例', round(k/n, 3), n)
json.dump(res, open('r15c-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
