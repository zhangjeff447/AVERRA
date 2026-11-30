"""R17 网格：按预注册跑 16 个设置 × 6 个起点 × 2 档成本。"""
import json
import numpy as np
from risk_sim import run_risk
from sim import metrics

CONFIGS = {
    'L 实盘现行': {},
    'A 不暂停': dict(th=None), 'A 门槛8%': dict(th=.08), 'A 门槛12%': dict(th=.12),
    'A 门槛15%': dict(th=.15), 'A 门槛20%': dict(th=.20),
    'B 冷却10天': dict(cool=10), 'B 冷却40天': dict(cool=40),
    'C 健康0天': dict(req=0), 'C 健康3天': dict(req=3), 'C 健康10天': dict(req=10),
    'D 直接满仓': dict(stages=((0, 1.),)), 'D 更慢四档': dict(stages=((0, .25), (5, .5), (10, .75), (15, 1.))),
    'E 7%减半10%清仓': dict(soft=.07, th=.10), 'E 10%减半15%清仓': dict(soft=.10, th=.15),
    'F 63天高点': dict(peak='rolling63'),
}
STARTS = [0, 21, 42, 63, 84, 105]
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))

res = {}
for bps in (10, 50):
    for name, kw in CONFIGS.items():
        rows = []
        for s in STARTS:
            r = run_risk(bps=bps, start=s, **kw)
            m = {p: metrics(r['curve'], *se) for p, se in PER.items()}
            m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
            rows.append(m)
        res[f'{name}|{bps}'] = rows
        med = {p: {k: float(np.median([x[p][k] for x in rows])) for k in ('CAGR_pct', 'maxDD_pct', 'Calmar', 'avg_invested')}
               for p in PER}
        print(bps, name, med, flush=True)
json.dump(res, open('r17-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
