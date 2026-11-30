"""R11-B：整日同向冲击。每个交易日所有成交价乘同一个 N(0,σ) 因子（模拟开盘到成交时点之间的大盘共同移动），
其余与实盘 10:00 口径相同。用法：python3 day_noise.py <σ bp> <起始 seed> <结束 seed> <临时目录>，结果追加到 day-noise.jsonl。"""
import json, sys
from pathlib import Path
from common import run, HERE
sys.path.insert(0, str(HERE)); from evaluate import summary
sigma, a, b, tmp = float(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
with open(HERE/'day-noise.jsonl', 'a') as log:
    for seed in range(a, b+1):
        out = tmp/f'd{sigma}-{seed}'
        run(out, extra=('--day-noise-bp', str(sigma), '--seed', str(seed)))
        s = summary(out/'RESULT.json')
        log.write(json.dumps(dict(sigma_bp=sigma, seed=seed, **{c: dict(final_nav=v['final_nav'], max_dd_unit=v['max_dd_unit'], pauses=v['pauses']) for c, v in s.items()}))+'\n')
        print(seed, {c: (v['final_nav'], v['pauses']) for c, v in s.items()}, flush=True)
