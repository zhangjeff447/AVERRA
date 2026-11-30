"""R15 第二步：滚动向前训练 + 评估。需要 scikit-learn。只读特征文件。
用法：python3 model.py all.csv.gz dev      # 开发期（2020–2022）
      python3 model.py all.csv.gz hold     # 留出期（模型定型后只跑一次）"""
import sys, json, math
import numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

SRC, PERIOD = sys.argv[1], sys.argv[2]
assert PERIOD in ('dev', 'hold')
YEARS = [2020, 2021, 2022] if PERIOD == 'dev' else [2023, 2024, 2025, 2026]
FEATS = ['r1','r5','r21','r63','r126','mom12_1','vol21','vol63','d_ma50','d_ma200','h52','dv_ratio','log_dv60',
         'udv50','cmf50','vcr','on21','id21','clv21','ts_rel','bigbuy21','first30_21','last30_21','rv21']
COST = 0.002   # 单边 10bp，每月全换手的保守假设

df = pd.read_csv(SRC)
df = df[df.day >= '2019-01-02']
days = np.array(sorted(df.day.unique())); di = {d: i for i, d in enumerate(days)}
df['di'] = df.day.map(di)
# 截面处理：排名标准化、超额标签、市场状态
g = df.groupby('day')
for f in FEATS: df['k_' + f] = g[f].rank(pct=True)
df['mkt_r21'] = g['r21'].transform('mean'); df['mkt_vol21'] = g['vol21'].transform('mean')
df['ex21'] = df.y21 - g['y21'].transform('mean')
df['lab'] = (df.ex21 > 0).astype(int)
X = ['k_' + f for f in FEATS] + ['mkt_r21', 'mkt_vol21']
print('缺失特征比例（用中位 0.5 填补，同 R15A）:', round(float(df[X].isna().mean().mean()), 5), flush=True)
df[X] = df[X].fillna(.5)
month_first = pd.Series(days).groupby(pd.Series(days).str[:7]).first().to_numpy()
train_days = set(days[::5]); eval_days = set(month_first)

def models():
    return dict(M1=make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=2000)),
                M2=HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=300,
                                                  min_samples_leaf=500, random_state=0))
preds = []
for Y in YEARS:
    start = f'{Y}-01-01'; first_i = di[days[days >= start][0]] if (days >= start).any() else None
    if first_i is None: continue
    tr = df[df.day.isin(train_days) & (df.di <= first_i - 23) & df.y21.notna()]
    te = df[df.day.isin(eval_days) & (df.day >= start) & (df.day < f'{Y+1}-01-01') & df.y21.notna()].copy()
    if len(te) == 0 or tr.lab.nunique() < 2: continue
    for name, m in models().items():
        m.fit(tr[X], tr.lab); te['p_' + name] = m.predict_proba(te[X])[:, 1]
    te['p_M0'] = te.groupby('day')['mom_score'].rank(pct=True)
    te['train_rows'] = len(tr); preds.append(te)
P = pd.concat(preds)

def evaluate(P, col):
    o = dict(auc=round(roc_auc_score(P.lab, P[col]), 4))
    P = P.copy(); P['q'] = P.groupby('day')[col].rank(pct=True, method='first')
    if col != 'p_M0':
        dec = pd.qcut(P[col], 10, labels=False, duplicates='drop')
        o['calibration'] = [dict(pred=round(a, 3), real=round(b, 3), n=int(c)) for a, b, c in
                            zip(P.groupby(dec)[col].mean(), P.groupby(dec).lab.mean(), P.groupby(dec).size())]
    for name, sel in (('top10pct', P.q > .9), ('top5', P.groupby('day')[col].rank(ascending=False, method='first') <= 5)):
        m = P[sel].groupby('day').ex21.mean() - COST
        srt = np.sort(m.to_numpy())
        o[name] = dict(months=len(m), mean_pct=round(m.mean()*100, 3), drop_best_pct=round(srt[:-1].mean()*100, 3),
                       win=round(float((m > 0).mean()), 2), t=round(float(m.mean()/(m.std(ddof=1)/math.sqrt(len(m)))), 2),
                       by_year={y: round(v*100, 3) for y, v in m.groupby(m.index.str[:4]).mean().items()})
    return o

res = dict(period=PERIOD, symbols=int(P.sym.nunique()), rows=len(P), months=int(P.day.nunique()),
           dropped_unlabeled=int(df[df.day.isin(eval_days) & df.y21.isna() & (df.day < days[-23])].shape[0]),
           models={c: evaluate(P, 'p_' + c) for c in ('M0', 'M1', 'M2')})
# 一只一只看：每只股票的概率档案
ps = P.groupby('sym').agg(months=('lab', 'size'), base_rate=('lab', 'mean'), mean_excess=('ex21', 'mean'),
                         p_M1=('p_M1', 'mean'), p_M2=('p_M2', 'mean'))
top = P[P.groupby('day')['p_M2'].rank(pct=True) > .9].groupby('sym').agg(top_months=('lab', 'size'), top_hit=('lab', 'mean'))
ps = ps.join(top).round(4); ps.to_csv(f'per-stock-{PERIOD}.csv')
P[['day', 'sym', 'ex21', 'lab', 'p_M0', 'p_M1', 'p_M2']].to_csv(f'preds-{PERIOD}.csv.gz', index=False)
json.dump(res, open(f'result-{PERIOD}.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
