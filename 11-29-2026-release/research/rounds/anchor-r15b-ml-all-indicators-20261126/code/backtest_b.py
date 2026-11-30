import json, sys, numpy as np
sys.path.insert(0, './research-workspace/r16')
import sim_sp
from risk_sim import run_risk
from sim import metrics
PER = dict(dev=('2020-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
res = {}
for cool in (20, 30):
    for name in ('A', 'B', 'C'):
        out = {}
        for bps in (10, 50):
            rows = []
            for seed in range(6):
                r = run_risk(bps=bps, noise_bp=10, seed=seed, cool=cool) if name == 'A' else sim_sp.run('MOM' if name == 'B' else 'ML', cool=cool, bps=bps, noise_bp=10, seed=seed)
                m = {p: metrics(r['curve'], *se) for p, se in PER.items()}; m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
                rows.append(m)
            out[bps] = rows
        res[f'{name}|{cool}'] = out
        md = lambda rows, p, k: float(np.median([x[p][k] for x in rows]))
        print(cool, name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER},
              '50bp', {p: (md(out[50], p, 'CAGR_pct'), md(out[50], p, 'maxDD_pct')) for p in PER}, 'pauses', np.median([x['pauses'] for x in out[10]]), flush=True)
json.dump(res, open('backtest-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
# 每月选股记录（无扰动、10bp、冷却 20）
picks = {m: sim_sp.run(m)['picks'] for m in ('MOM', 'ML')}
json.dump(picks, open('picks.json', 'w'), ensure_ascii=False, indent=0)
