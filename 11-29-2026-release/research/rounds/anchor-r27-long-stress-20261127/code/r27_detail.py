import sys, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r27')
import r27
from r27 import run, RETS
c, ev = run(RETS['HiVW'].rename('HiVW'), '1990-01-02', '2026-09-30')
s = c.nav; dd = s/s.cummax() - 1
t = dd.idxmin(); pk = s.loc[:t].idxmax(); rec = s.loc[t:][s.loc[t:] >= s.loc[pk]]
print('最大回撤', round(dd.min()*100, 1), '高点', pk.date(), '低点', t.date(), '恢复', rec.index[0].date() if len(rec) else None)
under = s < s.cummax(); g = (~under).cumsum(); lens = under.groupby(g).sum(); k = lens.idxmax()
seg = s[g == k]; print('最长水下 从', seg.index[0].date(), '到', seg.index[-1].date(), round(len(seg)/252, 1), '年')
yr = s.resample('YE').last().pct_change().dropna()
print('年度收益（刹车版）最差5年', {d.year: round(v*100, 1) for d, v in yr.nsmallest(5).items()})
b, _ = run(RETS['HiVW'].rename('HiVW'), '1990-01-02', '2026-09-30', brakes=False)
yb = b.nav.resample('YE').last().pct_change().dropna()
print('一直持有 最差5年', {d.year: round(v*100, 1) for d, v in yb.nsmallest(5).items()})
print('10年滚动年化（刹车版）最低', round(((s/s.shift(2520))**(1/10) - 1).min()*100, 1), '| 一直持有', round(((b.nav/b.nav.shift(2520))**(1/10) - 1).min()*100, 1))
# 校准：与实盘复刻 2018-01 至 2026-09
sys.path.insert(0, './research-workspace/r24'); sys.path.insert(0, './research-workspace/r16')
import os; os.chdir('./research-workspace/r16')
from r24 import run as live_run
L = live_run()['curve'].nav; L.index = pd.to_datetime(L.index)
lm = L.resample('ME').last().pct_change().loc['2018-02':'2026-09']
for nm, ser in (('代理+刹车', c.nav), ('代理一直持有', b.nav)):
    pm = ser.resample('ME').last().pct_change().loc['2018-02':'2026-09']
    a = pd.concat([lm, pm], axis=1).dropna()
    cg = lambda x: round(((1 + x).prod()**(12/len(x)) - 1)*100, 1)
    print('校准', nm, '月收益相关', round(a.corr().iloc[0, 1], 2), '年化 实盘复刻', cg(a.iloc[:, 0]), '代理', cg(a.iloc[:, 1]))
print('实盘复刻 2018–2026 最大回撤', round(((L/L.cummax()) - 1).min()*100, 1), '| 代理+刹车同期', round(((c.nav.loc['2018':]/c.nav.loc['2018':].cummax()) - 1).min()*100, 1))
