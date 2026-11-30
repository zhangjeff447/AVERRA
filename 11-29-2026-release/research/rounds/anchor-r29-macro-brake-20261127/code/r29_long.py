import sys; sys.path.insert(0, './research-workspace/r29')
from r27m import run, RETS, stats, window_ret
WIN = {'2000–02': ('2000-03-01', '2002-10-31'), '2007–09': ('2007-10-01', '2009-03-09'), '2020': ('2020-02-19', '2020-04-30'), '2022': ('2022-01-03', '2022-12-30')}
V = {'实盘现行': {}, 'C1 宏观亮10%/不亮15%(主)': dict(th_off=.15), 'C1 不亮12%': dict(th_off=.12), 'C1 不亮20%': dict(th_off=.20),
     'C2 恐慌不买只在宏观亮时': dict(stress_mode='macro'), '参照 取消恐慌不买': dict(use_stress=False), 'C1+C2': dict(th_off=.15, stress_mode='macro')}
for a, b in (('1990-01-02', '2026-09-30'), ('1955-01-03', '1989-12-29')):
    print('====', a, b)
    for name, kw in V.items():
        c, ev = run(RETS['HiVW'].rename('HiVW'), a, b, **kw); st = stats(c, ev)
        w = {k: window_ret(c, *se) for k, se in WIN.items()} if a.startswith('1990') else {}
        print(f"{name:20s} 年化 {st['CAGR']}% 回撤 {st['maxDD']}% 最差年 {st['worst_year']} 暂停 {st['pauses']} 在场 {st['invested']}%", {k: v[0] for k, v in w.items()}, flush=True)
