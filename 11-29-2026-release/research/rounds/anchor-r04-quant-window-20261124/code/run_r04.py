"""R04 一键复算：整理价格 → 冻结口径与 10:00 口径各跑一次（10/50bp 两档）→ 比较。"""
import json, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
COMMON = ['size_only','--extended','--monthly','100','--quant-slot','4','--no-intraday','--selective','--hybrid','delay-skip',
          '--missing-skip','--funding-mode','bull50_transfer100','--timing','standard']
def run(*a): subprocess.run([sys.executable, '-B', *a], cwd=HERE, check=True)
run('build_full_prices.py')
for name, extra in (('full-open', []), ('full-1000', ['--exec-window','1000','--exec-prices','data/exec-1000.json'])):
    if not (HERE/name).exists(): run('replay.py', *COMMON, *extra, '--output', name)
res = subprocess.run([sys.executable,'-B','evaluate.py','full-open/RESULT.json','full-1000/RESULT.json','data/exec-1000.json'],
                     cwd=HERE, check=True, capture_output=True, text=True).stdout
(HERE/'full-evaluation.json').write_text(res); print(res)
