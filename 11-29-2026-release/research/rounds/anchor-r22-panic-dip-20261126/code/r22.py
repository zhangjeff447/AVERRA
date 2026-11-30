"""R22：盘中急跌限价买单（事先挂单）vs 同环境开盘买。只读历史数据。"""
import json, datetime, csv, numpy as np, pandas as pd
y = json.load(open('QQQ.json'))['chart']['result'][0]; q = y['indicators']['quote'][0]
a = pd.DataFrame(dict(o=q['open'], h=q['high'], l=q['low'], c=q['close']),
                 index=[datetime.datetime.fromtimestamp(t, datetime.UTC).strftime('%Y-%m-%d') for t in y['timestamp']])
b = pd.read_csv('./research-workspace/r16/QQQ.csv', index_col='Date')[['Open', 'High', 'Low', 'Close']]; b.columns = list('ohlc')
m = pd.read_csv('qqq-intraday-daily.csv', index_col='day')[['o', 'h', 'l', 'c']]
D = pd.concat([a[a.index <= '2012-12-31'], b[(b.index > '2012-12-31')], m[m.index > b.index.max()]]).dropna()
D = D[~D.index.duplicated()].sort_index()
def cboe(p): return {datetime.datetime.strptime(r['DATE'], '%m/%d/%Y').strftime('%Y-%m-%d'): float(r['CLOSE']) for r in csv.DictReader(open(p))}
vix, vxn = pd.Series(cboe('./research-workspace/r16/VIX.csv')), pd.Series(cboe('./research-workspace/r16/VXN.csv'))
D['pc'] = D.c.shift(1); D['ma200'] = D.c.rolling(200).mean().shift(1)
D['vix'] = vix.reindex(D.index).ffill().shift(1); D['vxn'] = vxn.reindex(D.index).shift(1)
D['F1'] = D.pc < D.ma200
D['F2'] = np.where(D.index < '2009-09-14', D.vix >= 25, D.vxn >= 30)
D['F3'] = D.F1 & D.F2; D['F0'] = True
for n in (1, 5, 20): D[f'c{n}'] = D.c.shift(-n)        # 持有到 n 个交易日后收盘（0 = 当日收盘）
D = D.dropna(subset=['pc', 'ma200', 'c20'])
D['period'] = np.where(D.index <= '2012-12-31', 'dev', 'hold')
print('样本', D.index.min(), D.index.max(), len(D))
HOLD = {'当日': 'c', '次日': 'c1', '5日': 'c5', '20日': 'c20'}
res = {}
def stats(r):
    r = r.dropna(); s = np.sort(r)
    return dict(n=int(len(r)), mean=round(r.mean()*100, 2), win=round(float((r > 0).mean()), 2),
                worst10=round(s[:max(1, len(s)//10)].mean()*100, 2), worst=round(s[0]*100, 2)) if len(r) else dict(n=0)
for F in ('F0', 'F1', 'F2', 'F3'):
    for per in ('dev', 'hold'):
        E = D[D[F] & (D.period == per)]
        base = {h: stats(E[col]/E.o - 1) for h, col in HOLD.items()}      # 同环境开盘买
        res[f'{F}|{per}|对照开盘买'] = base
        for k in (.02, .03, .04):
            lim = E.pc*(1 - k); hit = E.l <= lim
            fill = np.minimum(E.o, lim)[hit]; X = E[hit]
            res[f'{F}|{per}|急跌{int(k*100)}%'] = {h: stats(X[col]/fill - 1) for h, col in HOLD.items()}
out = []
for key, v in res.items():
    F, per, name = key.split('|')
    out.append([F, per, name] + [f"{v[h]['mean']:+.2f}% 胜{v[h]['win']:.0%} 差10%{v[h]['worst10']:+.1f}% n{v[h]['n']}" if v[h]['n'] else '—' for h in HOLD])
T = pd.DataFrame(out, columns=['环境', '时段', '规则'] + list(HOLD))
pd.set_option('display.width', 250); pd.set_option('display.max_colwidth', 40)
print(T.to_string(index=False))
json.dump(res, open('r22-result.json', 'w'), ensure_ascii=False, indent=1)
D.to_pickle('daily.pkl')
