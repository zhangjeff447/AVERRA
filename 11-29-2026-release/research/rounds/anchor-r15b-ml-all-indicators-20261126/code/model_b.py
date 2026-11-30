"""R15B 第一部分：R15 的 24 个特征 + 10 个新指标，滚动训练，评估截面 = 每月最后一个交易日收盘。
用法：python3 model_b.py dev | hold"""
import sys, json, math
import numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

PERIOD = sys.argv[1]; assert PERIOD in ('dev', 'hold')
YEARS = [2020, 2021, 2022] if PERIOD == 'dev' else [2023, 2024, 2025, 2026]
OLD = ['r1','r5','r21','r63','r126','mom12_1','vol21','vol63','d_ma50','d_ma200','h52','dv_ratio','log_dv60',
       'udv50','cmf50','vcr','on21','id21','clv21','ts_rel','bigbuy21','first30_21','last30_21','rv21']
NEW = ['st_dir','st_dist','sl20','sl50','sl100','sl50_chg','r2_50','rsi14','er20','atr_pct']
FEATS = OLD + NEW
COST = 0.002
df = pd.read_csv('all.csv.gz').merge(pd.read_csv('newfeats.csv.gz'), on=['day', 'sym'], how='left')
CAL = sorted(json.load(open('calendar.json'))); NEXT = dict(zip(CAL[:-1], CAL[1:]))
days = np.array(sorted(df.day.unique())); di = {d: i for i, d in enumerate(days)}
df['di'] = df.day.map(di)
g = df.groupby('day')
for f in FEATS: df['k_' + f] = g[f].rank(pct=True)
df['mkt_r21'] = g['r21'].transform('mean'); df['mkt_vol21'] = g['vol21'].transform('mean')
X = ['k_' + f for f in FEATS] + ['mkt_r21', 'mkt_vol21']
print('缺失特征比例（填 0.5）:', round(float(df[X].isna().mean().mean()), 5), flush=True)
df[X] = df[X].fillna(.5)
df['ex21'] = df.y21 - g['y21'].transform('mean'); df['lab'] = (df.ex21 > 0).astype(int)
s = pd.Series(days); month_last = s.groupby(s.str[:7]).last().to_numpy()
eval_days = {d for d in month_last if d in NEXT}              # 决策月 = 下一交易日所在月份
train_days = set(days[::5])
def models():
    return dict(M1=make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=3000)),
                M2=HistGradientBoostingClassifier(max_depth=3, learning_rate=.05, max_iter=300, min_samples_leaf=500, random_state=0))
preds = []; imp = {}
for Y in YEARS:
    ev = sorted(d for d in eval_days if NEXT[d][:4] == str(Y))
    if not ev: continue
    cut = di[ev[0]] - 22
    tr = df[df.day.isin(train_days) & (df.di <= cut) & df.y21.notna()]
    te = df[df.day.isin(ev) & df.y21.notna()].copy()
    for name, m in models().items():
        m.fit(tr[X], tr.lab); te['p_' + name] = m.predict_proba(te[X])[:, 1]
        if name == 'M1': imp[Y] = dict(zip(X, m[-1].coef_[0]))
    te['p_M0'] = te.groupby('day')['mom12_1'].rank(pct=True)
    preds.append(te)
P = pd.concat(preds)
def evaluate(P, col):
    o = dict(auc=round(roc_auc_score(P.lab, P[col]), 4))
    P = P.copy(); P['q'] = P.groupby('day')[col].rank(pct=True, method='first')
    if col != 'p_M0':
        dec = pd.qcut(P[col], 10, labels=False, duplicates='drop')
        o['calibration'] = [dict(pred=round(a, 3), real=round(b, 3)) for a, b in zip(P.groupby(dec)[col].mean(), P.groupby(dec).lab.mean())]
    for name, sel in (('top10pct', P.q > .9), ('top5', P.groupby('day')[col].rank(ascending=False, method='first') <= 5)):
        m = P[sel].groupby('day').ex21.mean() - COST; srt = np.sort(m.to_numpy())
        o[name] = dict(months=len(m), mean_pct=round(m.mean()*100, 3), drop_best_pct=round(srt[:-1].mean()*100, 3),
                       win=round(float((m > 0).mean()), 2), t=round(float(m.mean()/(m.std(ddof=1)/math.sqrt(len(m)))), 2),
                       by_year={y: round(v*100, 3) for y, v in m.groupby(m.index.map(lambda d: NEXT[d][:4])).mean().items()})
    return o
coef = pd.DataFrame(imp).mean(axis=1).sort_values(key=abs, ascending=False)
res = dict(period=PERIOD, rows=len(P), months=int(P.day.nunique()), models={c: evaluate(P, 'p_' + c) for c in ('M0', 'M1', 'M2')},
           logistic_coef_top=coef.head(12).round(4).to_dict())
P[['day', 'sym', 'ex21', 'lab', 'p_M0', 'p_M1', 'p_M2']].to_csv(f'preds-{PERIOD}.csv.gz', index=False)
json.dump(res, open(f'result-{PERIOD}.json', 'w'), ensure_ascii=False, indent=1)
for c, v in res['models'].items():
    print(c, 'AUC', v['auc'], 'top10%', v['top10pct']['mean_pct'], v['top10pct']['by_year'], 'top5', v['top5']['mean_pct'])
print(res['logistic_coef_top'])
