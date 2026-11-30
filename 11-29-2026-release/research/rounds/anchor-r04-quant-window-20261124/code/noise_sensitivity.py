"""R04 暂停线敏感性：在冻结开盘口径上，每笔成交价乘以 N(0, σ) 的确定性扰动，看期末价值和暂停次数的摆动范围。
用法：python3 noise_sensitivity.py <σ bp> <起始 seed> <结束 seed> <临时输出目录>；结果追加到 noise-sensitivity.jsonl。"""
import json, subprocess, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE)); from evaluate import summary
sigma,a,b,tmp=float(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4])
COMMON=['size_only','--extended','--monthly','100','--quant-slot','4','--no-intraday','--selective','--hybrid','delay-skip',
        '--missing-skip','--funding-mode','bull50_transfer100','--timing','standard']
with open(HERE/'noise-sensitivity.jsonl','a') as log:
    for seed in range(a,b+1):
        out=tmp/f's{sigma}-{seed}'
        subprocess.run([sys.executable,'-B','replay.py',*COMMON,'--noise-bp',str(sigma),'--seed',str(seed),'--output',str(out)],cwd=HERE,check=True,capture_output=True)
        s=summary(out/'RESULT.json')
        log.write(json.dumps(dict(sigma_bp=sigma,seed=seed,**{c:dict(final_nav=v['final_nav'],max_dd_unit=v['max_dd_unit'],pauses=v['pauses']) for c,v in s.items()}))+'\n')
        print(seed,{c:(v['final_nav'],v['pauses']) for c,v in s.items()},flush=True)
