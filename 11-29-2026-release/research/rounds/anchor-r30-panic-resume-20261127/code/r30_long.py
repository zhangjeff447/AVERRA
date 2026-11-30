import sys; sys.path.insert(0, './research-workspace/r29')
from r27m import run, RETS, stats, window_ret
WIN = {'2000–02': ('2000-03-01', '2002-10-31'), '2007–09': ('2007-10-01', '2009-03-09'), '2020': ('2020-02-19', '2020-04-30'), '2022': ('2022-01-03', '2022-12-30')}
V = {'实盘现行': {}, 'P1 满5天(主)': dict(panic_resume=5, stress_mode='macro'), 'P1 满0天': dict(panic_resume=0, stress_mode='macro'), 'P1 满10天': dict(panic_resume=10, stress_mode='macro')}
for name, kw in V.items():
    c, ev = run(RETS['HiVW'].rename('HiVW'), '1990-01-02', '2026-09-30', **kw); st = stats(c, ev)
    print(f"{name:14s} 年化 {st['CAGR']}% 回撤 {st['maxDD']}% 最差年 {st['worst_year']} 暂停 {st['pauses']} 在场 {st['invested']}%",
          {k: window_ret(c, *se)[0] for k, se in WIN.items()}, '提前恢复', [str(e[0].date()) for e in ev if e[1] == 'EARLY_RESUME'], flush=True)
