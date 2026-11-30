import sys; sys.path.insert(0, './research-workspace/r27')
from r27 import run, RETS, stats, window_ret
WIN = {'2000–02': ('2000-03-01', '2002-10-31'), '2007–09': ('2007-10-01', '2009-03-09'), '2018–26': ('2018-01-02', '2026-09-30')}
V = {'只用波动缩放': dict(use_trend=False, use_stress=False, th=None), '+MA200': dict(use_stress=False, th=None),
     '+MA200+恐慌不买': dict(th=None), '全部刹车(实盘,暂停10%)': {}, '暂停门槛15%': dict(th=.15), '暂停门槛20%': dict(th=.20),
     '只用波动缩放+暂停10%': dict(use_trend=False, use_stress=False)}
for name, kw in V.items():
    c, ev = run(RETS['HiVW'].rename('HiVW'), '1990-01-02', '2026-09-30', **kw)
    st = stats(c, ev)
    print(name, {k: st[k] for k in ('CAGR', 'maxDD', 'worst_year', 'underwater_yrs', 'invested', 'pauses')}, {w: window_ret(c, *se) for w, se in WIN.items()}, flush=True)
