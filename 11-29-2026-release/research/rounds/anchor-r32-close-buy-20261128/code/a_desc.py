"""R32 A：描述性统计。"""
import sys, json, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r31'); sys.path.insert(0, './research-workspace/r16')
import r31sim as S
P1555 = json.load(open('./research-workspace/r21/exec-p1555.json'))     # {day:{figi:{o0930, o1000=p1555}}}
CAL, IDX, P = S.CAL, S.IDX, S.P
months = sorted({d[:7] for d in S.DAYS})
rows = []
for m in months:
    T = next(d for d in CAL if d[:7] == m); j = IDX[T]
    if j < 1 or T < '2018-02-01': continue
    T1 = CAL[j-1]
    for f, _ in S.select(T):
        h = P[f]['split']
        if T1 not in h or T not in h: continue
        p1555 = P1555.get(T1, {}).get(f, {}).get('o1000'); e1000 = P1555.get(T, {}).get(f)
        r10 = json.load(open('./research-workspace/r21/exec-p1000.json')) if False else None
        c1, o, = h[T1]['c'], h[T]['o']
        p10 = S.EXEC.get(T, {}).get(f); p10 = o*p10['o1000']/p10['o0930'] if p10 and p10.get('o0930') else None
        if not (p1555 and p10): continue
        rows.append(dict(month=m, f=f, a=c1/p1555-1, overnight=o/c1-1, morning=p10/o-1, total=p10/p1555-1))
A = pd.DataFrame(rows)
for per, (a, b) in {'2018–2026': ('2018', '2027'), '2019–22': ('2019', '2023'), '2023–26': ('2023', '2027')}.items():
    x = A[(A.month >= a) & (A.month < b)]
    se = x.total.std()/np.sqrt(len(x))
    print(f"{per} 月初入选股 {len(x)} 笔：上月末15:55→本月首日10:00 平均 {x.total.mean()*1e4:+.0f}bp（±{1.96*se*1e4:.0f}）中位 {x.total.median()*1e4:+.0f}bp；"
          f"拆分 15:55→收盘 {x.a.mean()*1e4:+.0f}、隔夜 {x.overnight.mean()*1e4:+.0f}、开盘→10:00 {x.morning.mean()*1e4:+.0f} bp；上涨比例 {(x.total>0).mean()*100:.0f}%")
A.to_csv('./research-workspace/r32/a1-month-entries.csv', index=False)
# A2：S&P 强势股隔夜 vs 盘中（用日线开收，全部合格强势股-日）
import gzip
on, intra = [], []
for d in S.DAYS[::1]:
    if d < '2018-02-01': continue
    vec = S.live_vectors(d)
    for v in vec:
        if not v['features'].get('eligible'): continue
        h = P[v['figi']]['split']; pr = CAL[IDX[d]-1]
        if d in h and pr in h: on.append(h[d]['o']/h[pr]['c']-1); intra.append(h[d]['c']/h[d]['o']-1)
on, intra = np.array(on), np.array(intra)
print(f"A2 合格强势股（实盘名单内）{len(on)} 个股票日：隔夜平均 {on.mean()*1e4:+.1f}bp（±{1.96*on.std()/np.sqrt(len(on))*1e4:.1f}），盘中平均 {intra.mean()*1e4:+.1f}bp（±{1.96*intra.std()/np.sqrt(len(intra))*1e4:.1f}）")
