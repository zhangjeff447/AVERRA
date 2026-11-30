"""R21：开盘预测规则（GB，逐年滚动训练于 S&P 大样本）应用到实盘宇宙，生成 exec-ml.json。"""
import json, gzip, numpy as np, pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
H = json.load(gzip.open('./research-workspace/r16/HISTORY-EXTENDED.json.gz')); P = H['prices']
sched = {x['year']: {m['figi']: m['symbol'] for m in x['selected']} for x in H['frozen']['schedule']}; al = H['aliases']
I = pd.concat([pd.read_csv('intraday-sp500.csv.gz'), pd.read_csv('intraday-extra.csv.gz')]).drop_duplicates(['sym', 'day'])
I = I.sort_values(['sym', 'day']); I['v_rel'] = I.v0930/I.groupby('sym').v0930.transform(lambda s: s.rolling(20).mean().shift(1))
I = I.set_index(['sym', 'day'])
E = pd.read_csv('intraday-etf.csv'); q = E[E.sym == 'QQQ'].set_index('day').sort_index()
q['q_gap'] = q.p0930/q.close.shift(1) - 1; q['q_f5'] = q.p0935/q.p0930 - 1
F = ['gap', 'f5', 'v_rel', 'q_gap', 'q_f5', 'r1', 'vol20', 'mom']
B = pd.read_pickle('broad.pkl').merge(q[['q_gap', 'q_f5']], left_on='day', right_index=True, how='left')
B = B.sort_values(['sym', 'day']); B['v_rel'] = B.v0930/B.groupby('sym').v0930.transform(lambda s: s.rolling(20).mean().shift(1))
B['gap'] = B.p0930/B.pc - 1; B['f5'] = B.p0935/B.p0930 - 1; B['lab'] = (B.p1000/B.p0935 > 1).astype(int)
B[F] = B[F].replace([np.inf, -np.inf], np.nan); B = B.dropna(subset=F); B['year'] = B.day.str[:4].astype(int)
models = {}
for typ in ('strong', 'weak'):
    S = B[B[typ]]
    for Y in range(2019, 2027):
        tr = S[S.year < Y]
        if len(tr) < 1000: continue          # 同 openmodel：训练样本不足的年份不预测（按 10:00）
        models[(typ, Y)] = HistGradientBoostingClassifier(max_depth=3, learning_rate=.05, max_iter=200, min_samples_leaf=1000, random_state=0).fit(tr[F], tr.lab)
base = json.load(open('exec-p1000.json')); e35 = json.load(open('exec-p0935.json'))
rows = []
for day, m in base.items():
    if day < '2019-01-01': continue
    for figi in m:
        if figi not in e35.get(day, {}): continue
        s = P[figi]['split']; ks = sorted(x for x in s if x < day)
        if len(ks) < 253: continue
        c = [s[k]['c'] for k in ks[-253:]]
        names = [sched.get(day[:4], {}).get(figi)] + list(al.get(figi, []))
        sym = next((n.replace('.', '-') for n in names if n and (n.replace('.', '-'), day) in I.index), None)
        r = I.loc[(sym, day)]
        ma50, ma200 = np.mean(c[-50:]), np.mean(c[-200:]); mom = .5*(c[-22]/c[-127] - 1 + c[-22]/c[-253] - 1)
        typ = 'strong' if c[-1] > ma50 > ma200 and mom > 0 else 'weak'
        rows.append(dict(day=day, figi=figi, typ=typ, gap=r.p0930/c[-1] - 1, f5=r.p0935/r.p0930 - 1, v_rel=r.v_rel,
                         q_gap=q.q_gap.get(day), q_f5=q.q_f5.get(day), r1=c[-1]/c[-2] - 1,
                         vol20=float(np.std(np.diff(np.log(c[-21:])), ddof=1)), mom=mom))
X = pd.DataFrame(rows); X[F] = X[F].replace([np.inf, -np.inf], np.nan)
out = {}; now_n = 0
for (typ, Y), g in X.groupby([X.typ, X.day.str[:4].astype(int)]):
    if (typ, Y) not in models: continue
    g = g.dropna(subset=F); p = models[(typ, Y)].predict_proba(g[F])[:, 1]
    now = p > .5 if typ == 'strong' else p < .5
    for (day, figi), nw in zip(zip(g.day, g.figi), now):
        src = e35 if nw else base; out.setdefault(day, {})[figi] = src[day][figi]; now_n += int(nw)
for day, m in base.items():          # 缺特征的退回 10:00
    for figi, v in m.items(): out.setdefault(day, {}).setdefault(figi, v)
json.dump(out, open('exec-ml.json', 'w')); print('ML 规则：', len(X), '个标的日，09:35 立即成交比例', round(now_n/len(X), 3))
