import sys, json, numpy as np
sys.path.insert(0, './research-workspace/r29'); sys.path.insert(0, './research-workspace/r16')
from r29 import run, metrics
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
RULES = {'实盘现行': {}, 'P1 满5天提前恢复(主)': dict(panic_resume=5, stress='macro'),
         'P1 满0天': dict(panic_resume=0, stress='macro'), 'P1 满10天': dict(panic_resume=10, stress='macro')}
md = lambda rs, p, k: float(np.median([x[p][k] for x in rs])); res = {}
for name, R in RULES.items():
    out = {b: [] for b in (10, 50)}
    for b in out:
        for seed in range(6):
            r = run(R, bps=b, noise_bp=10, seed=seed)
            m = {p: metrics(r['curve'], *se) for p, se in PER.items()}
            m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE'); m['early'] = [e[0] for e in r['events'] if e[1] == 'EARLY_RESUME']
            out[b].append(m)
    res[name] = out
    print(name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER},
          '暂停', int(np.median([x['pauses'] for x in out[10]])), '提前恢复日', out[10][0]['early'], flush=True)
B = res['实盘现行']
for name, out in res.items():
    if name == '实盘现行': continue
    ok = all(md(out[10], p, 'Calmar') > md(B[10], p, 'Calmar') and md(out[10], p, 'CAGR_pct') >= md(B[10], p, 'CAGR_pct') - 1
             and md(out[10], p, 'maxDD_pct') >= md(B[10], p, 'maxDD_pct') - 1 for p in PER)
    seeds = sum(1 for a, b in zip(out[10], B[10]) if all(a[p]['Calmar'] > b[p]['Calmar'] for p in PER))
    b50 = all(md(out[50], p, 'Calmar') > md(B[50], p, 'Calmar') for p in PER)
    print('判定', name, '两段达标' if ok else '未过', '种子', seeds, '/6', '50bp', b50, [(p, md(out[50], p, 'Calmar'), md(B[50], p, 'Calmar')) for p in PER])
json.dump(res, open('./research-workspace/r29/r30-replica.json', 'w'), ensure_ascii=False, indent=1, default=str)
