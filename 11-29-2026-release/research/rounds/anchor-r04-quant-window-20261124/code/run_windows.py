"""R04 窗口对比：开盘、09:35、09:45、10:00（同一 5 分钟来源）× 4 种入金时序 × 两档成本，配对比较开盘口径。
结果写入 windows-comparison.json，并打印汇总表。"""
import json, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); from evaluate import summary
COMMON = ['size_only','--extended','--monthly','100','--quant-slot','4','--no-intraday','--selective','--hybrid','delay-skip',
          '--missing-skip','--funding-mode','bull50_transfer100']
TIMES = ('0935','0945','1000')
for at in TIMES:
    subprocess.run([sys.executable,'-B','build_window_prices.py',at], cwd=HERE, check=True)
rows = []
for timing in ('standard','late_one','irregular','uneven'):
    base = HERE/'timing'/f'{timing}-open' if timing != 'standard' else HERE/'full-open'
    if not (base/'RESULT.json').exists():
        subprocess.run([sys.executable,'-B','replay.py',*COMMON,'--timing',timing,'--output',str(base)], cwd=HERE, check=True, capture_output=True)
    b = summary(base/'RESULT.json')
    for at in TIMES:
        d = HERE/'windows'/f'{timing}-{at}'
        if not (d/'RESULT.json').exists():
            subprocess.run([sys.executable,'-B','replay.py',*COMMON,'--timing',timing,'--exec-window','1000',
                            '--exec-prices',f'data/exec-{at}.json','--output',str(d)], cwd=HERE, check=True, capture_output=True)
        w = summary(d/'RESULT.json')
        for c in ('10','50'):
            rows.append(dict(timing=timing, window=at, cost_bps=int(c), final=w[c]['final_nav'],
                             delta_pct=round((w[c]['final_nav']/b[c]['final_nav']-1)*100,2),
                             delta_dd_pp=round((w[c]['max_dd_unit']-b[c]['max_dd_unit'])*100,2),
                             pauses=w[c]['pauses'], base_pauses=b[c]['pauses'], exec_missing=w[c]['exec_missing']))
(HERE/'windows-comparison.json').write_text(json.dumps(rows, indent=1, ensure_ascii=False))
print(f"{'窗口':6s}{'成本':>6s}{'期末差%(4种时序)':>34s}{'回撤差pp(4种时序)':>34s}")
for at in TIMES:
    for c in (10, 50):
        sel = [r for r in rows if r['window']==at and r['cost_bps']==c]
        print(f"{at:6s}{c:>5d}bp  {str([r['delta_pct'] for r in sel]):>32s}  {str([r['delta_dd_pp'] for r in sel]):>32s}")
