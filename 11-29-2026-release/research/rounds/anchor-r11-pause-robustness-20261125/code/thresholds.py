"""R11-C：暂停线邻域（8/10/12/15%/不暂停）× 4 种入金时序 × 两档成本，实盘 10:00 口径。
只报告敏感性，不用同一段历史挑参数（错题 Q11）。不暂停版本在 2025-05-21 因持有标的缺分红记录被数据检查拦截，单独见 no-pause 说明。结果写入 thresholds.json。"""
import json, sys
from pathlib import Path
from common import run, HERE
sys.path.insert(0, str(HERE)); from evaluate import summary
tmp = Path(sys.argv[1]); rows = []
done = {(r['timing'], r['threshold']) for r in json.loads((HERE/'thresholds.json').read_text())} if (HERE/'thresholds.json').exists() else set()
rows = json.loads((HERE/'thresholds.json').read_text()) if done else []
for timing in ('standard', 'late_one', 'irregular', 'uneven'):
    for th in (0.08, 0.09, 0.10, 0.11, 0.12, 0.15):
        if (timing, th) in done: continue
        out = tmp/f'{timing}-{th}'
        run(out, timing=timing, extra=('--pause-threshold', str(th)))
        s = summary(out/'RESULT.json')
        for c in ('10', '50'):
            rows.append(dict(timing=timing, threshold=th, cost_bps=int(c), final=s[c]['final_nav'], max_dd=s[c]['max_dd_unit'], pauses=s[c]['pauses']))
        (HERE/'thresholds.json').write_text(json.dumps(rows, indent=1))
        print(timing, th, {c: (s[c]['final_nav'], round(s[c]['max_dd_unit'], 3), s[c]['pauses']) for c in ('10','50')}, flush=True)
