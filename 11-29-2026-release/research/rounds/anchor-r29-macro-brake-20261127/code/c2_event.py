"""恐慌日（前一日 VIX≥30 或 VXN≥35）之后的收益：按宏观警报亮/不亮分组。1990–2026。"""
import sys, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r29'); import macro
from r27m import RETS, VIX, VXN
P = {k: (1 + RETS[k]).cumprod() for k in ('MKT', 'HiVW')}
idx = RETS.index[RETS.index >= '1990-01-02']
panic = ((VIX.reindex(idx) >= 30) | (VXN.reindex(idx) >= 35)).fillna(False)
mon = pd.Series([macro.on(d.strftime('%Y-%m-%d')) for d in idx], index=idx)
H = {'1个月': 21, '3个月': 63, '6个月': 126, '12个月': 252}
def fwd(px, d, h):
    j = px.index.get_loc(d)
    return px.iloc[j+h]/px.iloc[j] - 1 if j + h < len(px) else np.nan
# 每次恐慌"段落"只取第一天（与上一个恐慌日相隔 ≥20 个交易日算新的一段）
days = list(idx[panic.values]); eps = []
for d in days:
    if eps and idx.get_loc(d) - idx.get_loc(eps[-1][-1]) < 20: eps[-1].append(d)
    else: eps.append([d])
first = [e[0] for e in eps]
print('恐慌日', len(days), '恐慌段落', len(first), '其中宏观亮', sum(mon[d] for d in first), '不亮', sum(not mon[d] for d in first))
allday = {k: {h: np.nanmean([fwd(P[k], d, n) for d in idx[::5]]) for h, n in H.items()} for k in P}
for k, name in (('MKT', '全市场'), ('HiVW', '动量最强10%')):
    print(f'\n== {name}：恐慌段落第一天之后的收益（平均 / 上涨比例 / 最差）')
    for grp, sel in (('宏观亮', [d for d in first if mon[d]]), ('宏观不亮', [d for d in first if not mon[d]])):
        row = []
        for h, n in H.items():
            v = np.array([fwd(P[k], d, n) for d in sel]); v = v[~np.isnan(v)]
            row.append(f"{h} {v.mean()*100:+.1f}% / {(v > 0).mean()*100:.0f}% / {v.min()*100:+.1f}%")
        print(f'  {grp}（{len(sel)} 段）: ' + '；'.join(row))
    print('  所有日子平均: ' + '；'.join(f"{h} {v*100:+.1f}%" for h, v in allday[k].items()))
print('\n宏观不亮的恐慌段落:', [d.date().isoformat() for d in first if not mon[d]])
print('宏观亮的恐慌段落:', [d.date().isoformat() for d in first if mon[d]])
