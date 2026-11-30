"""R21 大样本：S&P 成分股"买入型"（强势）与"卖出型"（跌破 MA200）标的日，各时点相对 10:00 的平均走势。"""
import json, numpy as np, pandas as pd
d = pd.read_csv('./research-workspace/r15b/sp500-daily.csv.gz', usecols=['sym', 'day', 'o', 'c', 'v'])
IV = json.load(open('./research-workspace/r15b/intervals.json'))['intervals']
d = d.sort_values(['sym', 'day']); g = d.groupby('sym').c
d['pc'] = g.shift(1); d['ma50'] = g.transform(lambda x: x.rolling(50).mean().shift(1)); d['ma200'] = g.transform(lambda x: x.rolling(200).mean().shift(1))
d['c22'] = g.shift(22); d['c127'] = g.shift(127); d['c253'] = g.shift(253)
d['mom'] = .5*(d.c22/d.c127 - 1 + d.c22/d.c253 - 1)
d['r1'] = d.pc/g.shift(2) - 1
d['vol20'] = g.transform(lambda x: np.log(x).diff().rolling(20).std().shift(1))
d['strong'] = (d.pc > d.ma50) & (d.ma50 > d.ma200) & (d.mom > 0)
d['weak'] = d.pc < d.ma200
d['member'] = [any(a <= day < b for a, b in IV.get(s, [])) for s, day in zip(d.sym, d.day)]
I = pd.read_csv('intraday-sp500.csv.gz')
X = I.merge(d[['sym', 'day', 'pc', 'mom', 'r1', 'vol20', 'strong', 'weak', 'member']], on=['sym', 'day'])
X = X[X.member & (X.p1000 > 0) & (X.p0930 > 0) & (X.p0935 > 0)]
first = pd.Series(sorted(X.day.unique())); mf = set(first.groupby(first.str[:7]).first())
X['monthfirst'] = X.day.isin(mf)
X.to_parquet('broad.parquet') if False else X.to_pickle('broad.pkl')
T = ['p0930', 'p0935', 'p0945', 'p1000', 'p1030', 'p1100', 'p1200', 'p1400', 'p1530', 'p1555', 'close']
X['period'] = np.where(X.day < '2023-01-01', 'dev', 'hold')
out = {}
for typ, sign in (('strong', 1), ('weak', -1)):
    for scope in ('all', 'monthfirst'):
        S = X[X[typ] & (X.monthfirst if scope == 'monthfirst' else True)]
        for per, g in S.groupby('period'):
            # 按日等权：先日内平均再跨日平均，避免同一天大量相关样本
            o = {}
            for t in T:
                x = (g[t]/g.p1000 - 1)*1e4*sign
                daily = x.groupby(g.day).mean().dropna()
                o[t] = (round(daily.mean(), 2), round(1.96*daily.std()/np.sqrt(len(daily)), 2))
            out[f'{typ}|{scope}|{per}'] = dict(n=len(g), days=g.day.nunique(), cost_vs_1000=o)
            print(typ, scope, per, len(g), g.day.nunique(), {t: f'{v[0]:.1f}±{v[1]:.0f}' for t, v in o.items()}, flush=True)
json.dump(out, open('broad-profile.json', 'w'), ensure_ascii=False, indent=1)
