import sys, numpy as np, pandas as pd
sys.argv = ['x', './research-workspace/r28/fred']
src = open('./research-workspace/r28/r28_macro.py').read(); exec(src[:src.index('out = {}')])
ma200 = P.rolling(200).mean(); T1 = (P < ma200).fillna(False); T5 = (P/P.rolling(252).max() - 1 <= -.10).fillna(False)
def recent(sig, months=24): return sig.astype(float).rolling(int(21*months), min_periods=1).max().astype(bool)
macro_any = recent(IND['M2 10年-3月利差<0']) | IND['M3 信用利差一年扩大≥1点'] | IND['M4 萨姆规则']
RULES = {'一直持有': pd.Series(False, index=P.index), 'T1 跌破200日线': T1, 'T5 距高点-10%': T5,
         'T1 且 近24月宏观警报': T1 & macro_any, 'T5 且 近24月宏观警报': T5 & macro_any, '只看宏观警报': macro_any}
def evaluate(sig, a):
    m = P.index >= pd.Timestamp(a); pos = (~sig).shift(1, fill_value=True).astype(float)[m]
    nav = (1 + pos*MKT[m] + (1 - pos)*RF[m] - .001*pos.diff().abs().fillna(0)).cumprod()
    flips = int((pos.diff().abs() > 0).sum()/2)
    crash = {}
    for nm, (x, y) in {'2000–02': ('2000-03-24', '2002-10-09'), '2007–09': ('2007-10-09', '2009-03-09'), '2020': ('2020-02-19', '2020-03-23'), '2022': ('2021-11-08', '2022-10-14'), '1973–74': ('1973-01-11', '1974-10-03'), '1987': ('1987-08-25', '1987-12-04')}.items():
        if pd.Timestamp(x) >= pd.Timestamp(a): crash[nm] = round((nav[y]/nav[x] - 1)*100, 1)
    return round((nav.iloc[-1]**(252/len(nav)) - 1)*100, 1), round((nav/nav.cummax() - 1).min()*100, 1), round(float(pos.mean())*100), flips, crash
for a in ('1955-01-03', '1990-01-02'):
    print('====', a, '起')
    for k, s in RULES.items():
        c, dd, inv, fl, cr = evaluate(s, a); print(f'{k:16s} 年化 {c}%  最大回撤 {dd}%  在场 {inv}%  进出 {fl} 次  熊市区间收益 {cr}')
print('今天(数据末)：宏观警报近24月是否亮', bool(macro_any.iloc[-1]), {k: bool(recent(v).iloc[-1]) if 'M2' in k else bool(v.iloc[-1]) for k, v in IND.items()}, '| 跌破200日线', bool(T1.iloc[-1]), P.index[-1].date())
