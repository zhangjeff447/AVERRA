import sys, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r29'); sys.path.insert(0, './research-workspace/r16')
import macro, r29
from r29 import run, STRESS, CAL, IDX, DAYS
# 1) 复刻里：恐慌日中宏观"不亮"的有几天？那几天实盘规则实际挡住了多少买单？
base = run({}); alt = run(dict(stress='macro'))
st = sorted(d for d in STRESS if d in set(DAYS))
off = [d for d in st if not macro.on(CAL[IDX[d]-1])]
print('2018-01至2026-10 恐慌日', len(st), '其中宏观不亮', len(off), off[:40])
b, a = base['curve'], alt['curve']
diff = (a.nav/b.nav - 1).abs()
print('两条净值最大差异', round(float(diff.max())*100, 3), '%', '首次出现差异日', diff[diff > 1e-9].index[:3].tolist())
inv = b.loc[off, ['invested']].join(b.held.loc[off].apply(len).rename('n_held'))
print('这些日子实盘的仓位与持股数：'); print(inv.to_string())
