"""R11 公用：冻结主候选参数，实盘 10:00 成交口径。"""
import json, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
COMMON = ['size_only','--extended','--monthly','100','--quant-slot','4','--no-intraday','--selective','--hybrid','delay-skip',
          '--missing-skip','--funding-mode','bull50_transfer100','--exec-window','1000','--exec-prices','data/exec-1000.json']
def run(out, timing='standard', extra=()):
    out = Path(out)
    if not (out/'RESULT.json').exists():
        subprocess.run([sys.executable,'-B','replay.py',*COMMON,'--timing',timing,*extra,'--output',str(out)], cwd=HERE, check=True, capture_output=True)
    return json.loads((out/'RESULT.json').read_text())
