"""R04 稳健性：冻结研究已有的 4 种入金时序 × 两种成交时点 × 两档成本，配对比较。"""
import json, subprocess, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE)); from evaluate import summary
COMMON=['size_only','--extended','--monthly','100','--quant-slot','4','--no-intraday','--selective','--hybrid','delay-skip',
        '--missing-skip','--funding-mode','bull50_transfer100']
rows=[]
for timing in ('standard','late_one','irregular','uneven'):
    out={}
    for win,extra in (('open',[]),('1000',['--exec-window','1000','--exec-prices','data/exec-1000.json'])):
        d=HERE/'timing'/f'{timing}-{win}'
        if timing=='standard': d=HERE/('full-open' if win=='open' else 'full-1000')
        if not (d/'RESULT.json').exists():
            subprocess.run([sys.executable,'-B','replay.py',*COMMON,'--timing',timing,*extra,'--output',str(d)],cwd=HERE,check=True,capture_output=True)
        out[win]=summary(d/'RESULT.json')
    for c in ('10','50'):
        o,n=out['open'][c],out['1000'][c]
        rows.append(dict(timing=timing,cost_bps=int(c),open_final=o['final_nav'],w1000_final=n['final_nav'],
                         delta_final=round(n['final_nav']-o['final_nav'],2),delta_pct=round((n['final_nav']/o['final_nav']-1)*100,2),
                         open_dd=o['max_dd_unit'],w1000_dd=n['max_dd_unit'],delta_dd_pp=round((n['max_dd_unit']-o['max_dd_unit'])*100,2),
                         open_pauses=o['pauses'],w1000_pauses=n['pauses']))
(HERE/'timing-robustness.json').write_text(json.dumps(rows,indent=1,ensure_ascii=False))
for r in rows: print(r)
