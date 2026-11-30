import json, numpy as np
from risk_sim import run_risk
from sim import metrics, live_select, live_vectors
from signals import issuer_unique
# 自检：G0 的 gate_select 与 live_select 一致
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
CFG = {g: dict(gate=g, ma200_exit=(g != 'G5')) for g in ('G0', 'G1', 'G2', 'G3', 'G4', 'G5')}
res = {}
for cool in (20, 30):
    for g, kw in CFG.items():
        out = {}
        for bps in (10, 50):
            rows = []
            for seed in range(6):
                r = run_risk(bps=bps, noise_bp=10, seed=seed, cool=cool, **kw)
                m = {p: metrics(r['curve'], *se) for p, se in PER.items()}; m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
                rows.append(m)
            out[bps] = rows
        res[f'{g}|cool{cool}'] = out
        md = lambda rows, p, k: float(np.median([x[p][k] for x in rows]))
        print(cool, g, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER}, flush=True)
json.dump(res, open('r19-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
