"""R35：收集各规则的日度净值曲线（确定性，10bp 成本，无随机噪声），供配对区块自助法使用。"""
import sys, time, json, importlib.util
import pandas as pd
sys.path.insert(0, './research-workspace/r16')
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(__import__('pathlib').Path(path).parent)); spec.loader.exec_module(m); return m
R29 = load('r29m', './research-workspace/r29/r29.py')
R32 = load('r32m', './research-workspace/r32/r32sim.py')
R34 = load('r34m', './research-workspace/r31/r34sim.py')
RULES = [
 ('实盘现行', R29, {}),
 ('R24 急跌10%当天卖', R29, dict(crash=.10)),
 ('R24 跌破50日线卖', R29, dict(ma50=1)),
 ('R24 卖出后补位', R29, dict(refill=True)),
 ('R24 持有8只', R29, dict(n=8)),
 ('R24 每周复核', R29, dict(weekly=10)),
 ('R29 C1 宏观不亮时暂停线15%', R29, dict(th_off=.15)),
 ('R29 C2 恐慌不买只在宏观亮时', R29, dict(stress='macro')),
 ('R29 取消恐慌不买', R29, dict(stress='never')),
 ('R30 宏观平静恐慌5天后恢复', R29, dict(panic_resume=5, stress='macro')),
 ('R32 Q1 上月末15:55换仓', R32, dict(q1='1555')),
 ('R32 Q3 跌破200日线当天15:30卖', R32, dict(q3='1530')),
 ('R34 卖出后次日可买回(旧实盘)', R34, dict(live_rebuy=True)),
]
names = sys.argv[1:] or [r[0] for r in RULES]
for name, mod, R in RULES:
    if name not in names: continue
    t = time.time()
    c = mod.run(R, bps=10)['curve']
    c[['nav']].to_csv(f'./research-workspace/r35/curve-{RULES.index((name, mod, R)):02d}.csv')
    print(json.dumps(dict(rule=name, seconds=round(time.time()-t), days=len(c), first=c.index[0], last=c.index[-1])), flush=True)
