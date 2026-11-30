"""R11 第二轮批量：C1 two_close、C2 avg3 × 阈值 8/9/10/11/12/15% × 4 种入金时序；
再在 10% 阈值、standard 时序下跑整日冲击 σ=50bp、seed 1–20（与第一轮现行规则相同种子）。
可分段续跑，结果写入 round2.json。用法：python3 round2.py <临时目录> [最长秒数]"""
import json, sys, time
from pathlib import Path
from common import run, HERE
sys.path.insert(0, str(HERE)); from evaluate import summary
tmp, budget = Path(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else 1e9
t0 = time.time(); path = HERE/'round2.json'
rows = json.loads(path.read_text()) if path.exists() else []
done = {(r['rule'], r['kind'], r['timing'], r['threshold'], r.get('seed')) for r in rows}
jobs = [(rule, 'threshold', timing, th, None) for rule in ('two_close', 'avg3')
        for timing in ('standard', 'late_one', 'irregular', 'uneven') for th in (0.08, 0.09, 0.10, 0.11, 0.12, 0.15)]
jobs += [(rule, 'noise', 'standard', 0.10, seed) for rule in ('two_close', 'avg3') for seed in range(1, 21)]
for job in jobs:
    if job in done: continue
    if time.time() - t0 > budget: print('时间到，稍后续跑'); break
    rule, kind, timing, th, seed = job
    extra = ['--pause-confirm', rule, '--pause-threshold', str(th)]
    if kind == 'noise': extra += ['--day-noise-bp', '50', '--seed', str(seed)]
    out = tmp/f'{rule}-{kind}-{timing}-{th}-{seed}'
    run(out, timing=timing, extra=extra)
    s = summary(out/'RESULT.json')
    for c in ('10', '50'):
        rows.append(dict(rule=rule, kind=kind, timing=timing, threshold=th, seed=seed, cost_bps=int(c),
                         final=s[c]['final_nav'], max_dd=s[c]['max_dd_unit'], pauses=s[c]['pauses']))
    path.write_text(json.dumps(rows, indent=1))
print('完成', len({(r['rule'], r['kind'], r['timing'], r['threshold'], r['seed']) for r in rows}), '/', len(jobs))
