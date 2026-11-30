"""R21 开盘预测规则：09:35 预测 09:35→10:00 涨跌，决定 09:35 成交还是 10:00 成交。"""
import json, numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import HistGradientBoostingClassifier
X = pd.read_pickle('broad.pkl')
E = pd.read_csv('intraday-etf.csv'); q = E[E.sym == 'QQQ'].set_index('day').sort_index()
q['q_gap'] = q.p0930/q.close.shift(1) - 1; q['q_f5'] = q.p0935/q.p0930 - 1
X = X.merge(q[['q_gap', 'q_f5']], left_on='day', right_index=True, how='left')
X = X.sort_values(['sym', 'day'])
X['v_rel'] = X.v0930/X.groupby('sym').v0930.transform(lambda s: s.rolling(20).mean().shift(1))
X['gap'] = X.p0930/X.pc - 1; X['f5'] = X.p0935/X.p0930 - 1
X['y'] = X.p1000/X.p0935 - 1
F = ['gap', 'f5', 'v_rel', 'q_gap', 'q_f5', 'r1', 'vol20', 'mom']
X[F] = X[F].replace([np.inf, -np.inf], np.nan)
X = X.dropna(subset=F + ['y']); X['year'] = X.day.str[:4].astype(int)
EXTRA = 5.0   # 09:35 额外成本（预注册），压力测试 10
out = {}; preds = []
for typ, sign in (('strong', 1), ('weak', -1)):
    S = X[X[typ]].copy(); S['lab'] = (S.y > 0).astype(int)
    for Y in range(2019, 2027):
        tr = S[S.year < Y]; te = S[S.year == Y].copy()
        if len(tr) < 1000 or not len(te): continue
        ms = dict(LR=make_pipeline(StandardScaler(), LogisticRegression(C=.5, max_iter=2000)),
                  GB=HistGradientBoostingClassifier(max_depth=3, learning_rate=.05, max_iter=200, min_samples_leaf=1000, random_state=0))
        for n, m in ms.items():
            m.fit(tr[F], tr.lab); te['p_' + n] = m.predict_proba(te[F])[:, 1]
        te['typ'] = typ; preds.append(te[['sym', 'day', 'typ', 'y', 'monthfirst', 'p_LR', 'p_GB']])
P = pd.concat(preds); P['period'] = np.where(P.day < '2023-01-01', 'dev', 'hold')
def cost(P, rule, extra):
    # 返回相对"固定 10:00 成交"的成本（bp，正=更差），按日等权
    now = rule(P)   # True = 09:35 立即成交
    c35 = np.where(P.typ == 'strong', -P.y, P.y)*1e4 + extra       # 09:35 成交相对 10:00 的成本
    c = np.where(now, c35, 0.)
    s = pd.Series(c, index=P.index).groupby(P.day).mean()
    return round(s.mean(), 2), round(1.96*s.std()/np.sqrt(len(s)), 2), round(float(now.mean()), 2)
for name, rule in dict(固定0935=lambda P: np.ones(len(P), bool),
                       LR=lambda P: np.where(P.typ == 'strong', P.p_LR > .5, P.p_LR < .5),
                       GB=lambda P: np.where(P.typ == 'strong', P.p_GB > .5, P.p_GB < .5)).items():
    for extra in (5., 10.):
        for (typ, per), g in P.groupby(['typ', 'period']):
            out[f'{name}|{extra}|{typ}|{per}'] = cost(g, rule, extra)
            if extra == 5.: print(name, typ, per, '成本(bp)±, 立即成交比例', cost(g, rule, extra), flush=True)
from sklearn.metrics import roc_auc_score
for (typ, per), g in P.groupby(['typ', 'period']):
    print('AUC', typ, per, round(roc_auc_score(g.y > 0, g.p_LR), 4), round(roc_auc_score(g.y > 0, g.p_GB), 4))
json.dump(out, open('openmodel-result.json', 'w'), ensure_ascii=False, indent=1)
P.to_pickle('openmodel-preds.pkl')
