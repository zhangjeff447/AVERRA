import json, numpy as np
from risk_sim import run_risk
from sim import metrics
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
SLOW = ((0, .25), (5, .5), (10, .75), (15, 1.))
CONFIGS = {'L 实盘现行': {}, 'B 冷却30天': dict(cool=30), 'B 冷却40天': dict(cool=40), 'B 冷却50天': dict(cool=50), 'B 冷却60天': dict(cool=60),
           'D 更慢四档': dict(stages=SLOW), 'D 四档 0/3/6/9': dict(stages=((0, .25), (3, .5), (6, .75), (9, 1.))),
           'D 四档 0/10/20/30': dict(stages=((0, .25), (10, .5), (20, .75), (30, 1.))),
           'F 63天高点': dict(peak='rolling63'), '探索 冷却40+四档': dict(cool=40, stages=SLOW)}
res = {}
for bps in (10, 50):
    for name, kw in CONFIGS.items():
        rows = []
        for seed in range(6):
            r = run_risk(bps=bps, noise_bp=10, seed=seed, **kw)
            m = {p: metrics(r['curve'], *se) for p, se in PER.items()}; m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
            rows.append(m)
        base = run_risk(bps=bps, **kw); mb = {p: metrics(base['curve'], *se) for p, se in PER.items()}
        res[f'{name}|{bps}'] = dict(noisy=rows, clean=mb)
        print(bps, name, 'dev', [x['dev']['Calmar'] for x in rows], 'hold', [x['hold']['Calmar'] for x in rows], flush=True)
json.dump(res, open('r17b-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
