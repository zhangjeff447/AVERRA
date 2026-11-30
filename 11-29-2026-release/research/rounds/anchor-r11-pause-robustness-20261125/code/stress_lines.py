"""R11 补充：VIX/VXN 买入暂停线的作用。冻结 30/35；对照 不过滤、25/30、35/40；4 种入金时序 × 两档成本，实盘 10:00 口径。"""
import json, subprocess, sys
from pathlib import Path
from common import run, HERE
sys.path.insert(0, str(HERE)); from evaluate import summary
tmp = Path(sys.argv[1]); path = HERE/'stress-lines.json'
rows = json.loads(path.read_text()) if path.exists() else []
done = {(r['timing'], r['lines']) for r in rows}
for timing in ('standard', 'late_one', 'irregular', 'uneven'):
    for lines in ('none', '25,30', '30,35', '35,40'):
        if (timing, lines) in done: continue
        out = tmp/f'{timing}-{lines}'
        try:
            run(out, timing=timing, extra=('--stress-lines', lines)); s = summary(out/'RESULT.json')
            for c in ('10', '50'):
                rows.append(dict(timing=timing, lines=lines, cost_bps=int(c), final=s[c]['final_nav'], max_dd=s[c]['max_dd_unit'], pauses=s[c]['pauses'], status='COMPLETE'))
        except subprocess.CalledProcessError as e:
            msg = (e.stdout or b'').decode()[-300:]
            for c in ('10', '50'): rows.append(dict(timing=timing, lines=lines, cost_bps=int(c), status='BLOCKED', detail=msg))
        path.write_text(json.dumps(rows, indent=1, ensure_ascii=False))
        print(timing, lines, [(r['final'], r['max_dd']) if r['status']=='COMPLETE' else 'BLOCKED' for r in rows[-2:]], flush=True)
