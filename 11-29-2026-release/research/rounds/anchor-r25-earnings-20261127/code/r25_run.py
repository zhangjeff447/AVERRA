"""R25 运行：python3 r25_run.py <earnings-8k.json>（在 ./research-workspace/r16 目录下运行）。按 预注册.md。"""
import json, sys, bisect, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r25'); sys.path.insert(0, './research-workspace/r16')
import r25
from r25 import run, P, CAL, IDX, metrics
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
U = json.load(open('./research-workspace/r25/universe.json'))
raw = json.load(open(sys.argv[1]))
from datetime import datetime
from zoneinfo import ZoneInfo
ET = ZoneInfo('America/New_York')
def reaction(accepted):
    # EDGAR acceptanceDateTime 是真正的 UTC（已用 AAPL 16:30 ET 盘后、JPM 06:45 ET 盘前的夏/冬令时差核对）
    x = datetime.fromisoformat(accepted.replace('Z', '+00:00')).astimezone(ET)
    d, t = x.date().isoformat(), x.strftime('%H:%M')
    j = bisect.bisect_left(CAL, d)
    if j < len(CAL) and CAL[j] == d and t < '09:30': return d
    j = bisect.bisect_right(CAL, d)
    return CAL[j] if j < len(CAL) else None
for u in U:
    evs = raw.get(u['cik'], {}).get('events', [])
    r25.EARN[u['figi']] = sorted({x for x in (reaction(e['accepted']) for e in evs) if x})
cover = sum(1 for u in U if r25.EARN[u['figi']]); print('有财报日的标的', cover, '/', len(U))
nv = [u['figi'] for u in U if u['symbol'] == 'NVDA'][0]; print('NVDA 反应日(2024-2025)', [x for x in r25.EARN[nv] if '2024' <= x < '2026'])
# 描述：持仓股反应日 vs 其他日
base = run(probe=True); ER, NR = [], []
for day, row in base['curve'].iterrows():
    for f in row.held:
        h = P[f]['split']; pr = CAL[IDX[day]-1]
        if day in h and pr in h:
            (ER if day in r25.EARN.get(f, ()) else NR).append(h[day]['c']/h[pr]['c'] - 1)
ER, NR = np.array(ER), np.array(NR)
print('持仓反应日', len(ER), '均值%', round(ER.mean()*100, 2), '跌≥10%占比%', round((ER <= -.1).mean()*100, 1), '| 其他日 均值%', round(NR.mean()*100, 3), '跌≥10%占比%', round((NR <= -.1).mean()*100, 2))
A = pd.read_csv('./research-workspace/r24/A-crash-events.csv')
sym2f = {u['symbol']: u['figi'] for u in U}
hit = sum(1 for _, a in A.iterrows() if CAL[IDX[a.day]-1] in r25.EARN.get(sym2f.get(a.sym), ()))
print('R24 的 52 次暴跌中落在财报反应日', hit)
RULES = {'实盘现行': {}, 'E1 财报前减半(主)': dict(pre=.5), 'E1 减到25%': dict(pre=.25), 'E1 减到75%': dict(pre=.75),
         'E2 财报前清仓': dict(pre=0.), 'E3 财报前5日不新开仓': dict(no_entry=5),
         'E4 财报跳空-7%卖': dict(gap=.07), 'E4 -5%': dict(gap=.05), 'E4 -10%': dict(gap=.10)}
res = {}
for name, R in RULES.items():
    out = {b: [] for b in (10, 50)}
    for b in out:
        for seed in range(6):
            r = run(R, bps=b, noise_bp=10, seed=seed)
            out[b].append({p: metrics(r['curve'], *se) for p, se in PER.items()})
    res[name] = out
md = lambda rs, p, k: float(np.median([x[p][k] for x in rs]))
B = res['实盘现行']
for name, out in res.items():
    ok = all(md(out[10], p, 'Calmar') > md(B[10], p, 'Calmar') and md(out[10], p, 'CAGR_pct') >= md(B[10], p, 'CAGR_pct') - 1
             and md(out[10], p, 'maxDD_pct') >= md(B[10], p, 'maxDD_pct') - 1 for p in PER)
    seeds = sum(1 for a, b in zip(out[10], B[10]) if all(a[p]['Calmar'] > b[p]['Calmar'] for p in PER))
    b50 = all(md(out[50], p, 'Calmar') > md(B[50], p, 'Calmar') for p in PER)
    print(name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER},
          '两段' if ok else '未过', '种子', seeds, '50bp', b50, flush=True)
json.dump(res, open('./research-workspace/r25/r25-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
