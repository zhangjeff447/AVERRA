"""R15A：在实盘同一宇宙（ANNUAL100 历年 223 只）上做日线机器学习初步框架。
只读历史数据，不联网、不下单。
用法：python3 ml223.py dev    # 预测 2019–2022（开发期）
      python3 ml223.py hold   # 预测 2023-01 起（留出期，模型定型后只跑一次）"""
import gzip, json, math, sys, warnings
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.linear_model import LinearRegression, Ridge, LassoCV, LogisticRegression
from sklearn.ensemble import RandomForestRegressor, HistGradientBoostingRegressor, HistGradientBoostingClassifier
from sklearn.model_selection import TimeSeriesSplit
from signals import features as live_features, choose, issuer_unique, outcome
warnings.filterwarnings('ignore')

HERE = Path(__file__).resolve().parent
PERIOD = sys.argv[1]; assert PERIOD in ('dev', 'hold')
YEARS = [2019, 2020, 2021, 2022] if PERIOD == 'dev' else [2023, 2024, 2025, 2026]
COST = 0.002

d = json.load(gzip.open(HERE/'HISTORY-EXTENDED.json.gz'))
P, aliases = d['prices'], d['aliases']
cash_events = [x for x in d['terminal'] if x.get('currency') == 'USD']
CAL = sorted(P['BBG001S5N8V8']['all']); CI = pd.Index(CAL); IDX = {x: i for i, x in enumerate(CAL)}
cohort = {x['year']: {m['figi']: m['symbol'] for m in x['selected']} for x in d['frozen']['schedule']}

FEATS = ['r1', 'r5', 'r21', 'r63', 'r126', 'mom6_1', 'mom12_1', 'mom_score', 'vol21', 'vol63', 'd_ma50', 'd_ma200',
         'h52', 'dv_ratio', 'log_dv60', 'udv50', 'cmf50', 'vcr', 'on21', 'id21', 'clv21', 'ts_rel', 'bigbuy21']
NAMES = dict(r1='1日涨幅', r5='5日涨幅', r21='21日涨幅', r63='63日涨幅', r126='126日涨幅', mom6_1='6-1月动量',
             mom12_1='12-1月动量', mom_score='实盘动量分', vol21='21日波动', vol63='63日波动', d_ma50='距MA50',
             d_ma200='距MA200', h52='距52周高点', dv_ratio='5/60成交额比', log_dv60='成交额规模', udv50='上涨日量比(吸筹)',
             cmf50='CMF(吸筹)', vcr='波动收敛', on21='21日隔夜涨幅', id21='21日日内涨幅', clv21='收盘位置',
             ts_rel='每笔成交额(大单代理)', bigbuy21='大单×涨跌累计', mkt_r21='市场21日涨幅', mkt_vol21='市场波动')

def frame(figi):
    a = pd.DataFrame.from_dict(P[figi]['all'], orient='index').reindex(CI)
    o, h, l, c, v, n = (a[k].astype(float) for k in 'ohlcvn')
    r = c/c.shift(1) - 1; lr = np.log(c/c.shift(1))
    f = pd.DataFrame(index=CI)
    for k in (1, 5, 21, 63, 126): f[f'r{k}'] = c/c.shift(k) - 1
    f['mom12_1'] = c.shift(21)/c.shift(252) - 1; f['mom6_1'] = c.shift(21)/c.shift(126) - 1
    f['mom_score'] = .5*(f.mom12_1 + f.mom6_1)
    f['vol21'] = lr.rolling(21).std(); f['vol63'] = lr.rolling(63).std()
    f['d_ma50'] = c/c.rolling(50).mean() - 1; f['d_ma200'] = c/c.rolling(200).mean() - 1
    f['h52'] = c/h.rolling(252).max()
    dv = c*v; f['dv_ratio'] = dv.rolling(5).mean()/dv.rolling(60).mean(); f['log_dv60'] = np.log(dv.rolling(60).mean())
    f['udv50'] = v.where(r > 0, 0).rolling(50).sum()/(v.where(r < 0, 0).rolling(50).sum() + 1)
    clv = (((c-l) - (h-c))/(h-l)).where(h > l, 0)
    f['cmf50'] = (clv*v).rolling(50).sum()/v.rolling(50).sum()
    f['vcr'] = lr.rolling(20).std()/lr.rolling(100).std()
    f['on21'] = np.log(o/c.shift(1)).rolling(21).sum(); f['id21'] = np.log(c/o).rolling(21).sum()
    f['clv21'] = clv.rolling(21).mean()
    ts = v/n.replace(0, np.nan); tsm = ts.rolling(60).mean()
    f['ts_rel'] = ts.rolling(5).mean()/tsm; f['bigbuy21'] = (np.sign(r)*(ts/tsm - 1)).rolling(21).sum()
    f['y21'] = o.shift(-22)/o.shift(-1) - 1          # 特征日收盘后：明天开盘买，21 日后开盘卖
    f['figi'] = figi
    return f

rows = []
for figi in P:
    f = frame(figi)
    yr = pd.Series(CAL[1:] + ['9999-12-31'], index=CI).str[:4]   # 按"买入日"所在年份的冻结名单，与实盘一致
    f = f[[figi in cohort.get(y, {}) for y in yr] & (f.index >= '2017-12-29')]
    rows.append(f)
df = pd.concat(rows).rename_axis('day').reset_index()
df = df[df.mom12_1.notna() & df.vol63.notna()]
df['di'] = df.day.map(IDX)
g = df.groupby('day')
for f in FEATS: df['k_' + f] = g[f].rank(pct=True)
df['mkt_r21'] = g['r21'].transform('mean'); df['mkt_vol21'] = g['vol21'].transform('mean')
df['ex21'] = (df.y21 - g['y21'].transform('mean')).clip(-.5, .5)
X = ['k_' + f for f in FEATS] + ['mkt_r21', 'mkt_vol21']
print('缺失特征比例（用中位 0.5 填补）:', round(float(df[X].isna().mean().mean()), 4))
df[X] = df[X].fillna(.5)

# 月度评估截面：特征日 = 每月首个交易日的前一交易日（与实盘相同）
months = sorted({x['first']: x for x in d['signals']}.values(), key=lambda x: x['first'])
def month_eval(rec):
    first, prior, month = rec['first'], rec['prior'], rec['month']
    last = max(x for x in CAL if x[:7] == month)
    mem = cohort[month[:4]]; out = []
    for figi, sym in mem.items():
        lf, _ = live_features(P[figi], CAL, prior)
        lab = outcome(P[figi], first, last, cash_events, set(aliases.get(figi, [sym])))
        out.append(dict(figi=figi, symbol=sym, features=lf or {}, ret=lab['return_value']))
    return out

def models():
    return {
        'OLS': ('reg', LinearRegression()),
        'Ridge': ('reg', Ridge(alpha=10.0)),
        'Lasso': ('reg', LassoCV(cv=TimeSeriesSplit(5), alphas=30, max_iter=5000)),
        'RandomForest': ('reg', RandomForestRegressor(n_estimators=200, max_depth=5, min_samples_leaf=200,
                                                      max_features=.5, n_jobs=2, random_state=0)),
        'GBTree': ('reg', HistGradientBoostingRegressor(max_depth=3, learning_rate=.05, max_iter=300,
                                                        min_samples_leaf=500, random_state=0)),
        'Logistic': ('clf', LogisticRegression(C=1.0, max_iter=3000)),
        'GBTreeClf': ('clf', HistGradientBoostingClassifier(max_depth=3, learning_rate=.05, max_iter=300,
                                                            min_samples_leaf=500, random_state=0)),
    }

def spearman(a, b):
    a = pd.Series(a).rank(); b = pd.Series(b).rank()
    return float(np.corrcoef(a, b)[0, 1])

results = []; coefs = {}; importances = {}
for Y in YEARS:
    recs = [r for r in months if r['first'][:4] == str(Y)]
    if not recs: continue
    cut = IDX[recs[0]['prior']] - 22
    tr = df[(df.di <= cut) & df.y21.notna()].sort_values(['day', 'figi'])
    fitted = {}
    for name, (kind, m) in models().items():
        if kind == 'reg': m.fit(tr[X], tr.ex21)
        else: m.fit(tr[X], (tr.ex21 > 0).astype(int))
        fitted[name] = (kind, m)
        if name in ('Lasso', 'Ridge', 'OLS'): coefs.setdefault(name, []).append(dict(zip(X, m.coef_)))
        if name == 'RandomForest': importances.setdefault(name, []).append(dict(zip(X, m.feature_importances_)))
        if name == 'Lasso': coefs.setdefault('Lasso_alpha', []).append(float(m.alpha_))
    for rec in recs:
        ev = month_eval(rec)
        snap = df[df.day == rec['prior']].set_index('figi')
        live = [x['figi'] for x in choose(ev, 'MOM5')]
        elig = issuer_unique(sorted([v for v in ev if v['features'].get('eligible')],
                                    key=lambda r: (-r['features']['score'], r['figi'])))
        rets = {v['figi']: v['ret'] for v in ev}
        known = [f for f in snap.index if rets.get(f) is not None]
        if len(known) < 50: continue
        univ = float(np.mean([rets[f] for f in known]))
        def basket(fs):
            if not fs: return 0.0
            w = min(.2, 1/len(fs)); rs = [rets.get(f) for f in fs]
            return None if any(r is None for r in rs) else sum(w*r for r in rs)
        base = basket(live)
        row = dict(month=rec['month'], year=Y, universe=univ, live=base, n_elig=len(elig))
        lsc = {v['figi']: v['features'].get('score') for v in ev}
        preds = {'M0_mom': pd.Series([lsc.get(f) if lsc.get(f) is not None else snap.loc[f, 'mom_score'] for f in snap.index], index=snap.index)}
        for name, (kind, m) in fitted.items():
            p = m.predict(snap[X]) if kind == 'reg' else m.predict_proba(snap[X])[:, 1]
            preds[name] = pd.Series(p, index=snap.index)
        for name, p in preds.items():
            pk = p[[f for f in known]]
            row[f'IC_{name}'] = spearman(pk.values, [rets[f] for f in pk.index])
            row[f'A_{name}'] = basket(list(p.sort_values(ascending=False).index[:5]))
            cand = [v['figi'] for v in elig if v['figi'] in p.index]
            pickB = sorted(cand, key=lambda f: -p[f])[:5] if len(cand) > 5 else cand
            row[f'B_{name}'] = basket(pickB)
            row[f'Bsame_{name}'] = len(set(pickB) & set(live))
        results.append(row)
R = pd.DataFrame(results)

def summary(series):
    s = series.dropna(); srt = np.sort(s.to_numpy())
    return dict(months=len(s), mean_pct=round(s.mean()*100, 3), drop_best_pct=round(srt[:-1].mean()*100, 3),
                win=round(float((s > 0).mean()), 2), t=round(float(s.mean()/(s.std(ddof=1)/math.sqrt(len(s)))), 2),
                by_year={int(y): round(v*100, 3) for y, v in s.groupby(R.loc[s.index, 'year']).mean().items()})

out = dict(period=PERIOD, months=len(R), live_vs_universe=summary(R.live - R.universe), models={})
for name in ['M0_mom'] + list(models()):
    ic = R[f'IC_{name}']
    out['models'][name] = dict(
        IC=dict(mean=round(ic.mean(), 4), t=round(ic.mean()/(ic.std(ddof=1)/math.sqrt(len(ic))), 2)),
        A_top5_vs_universe=summary(R[f'A_{name}'] - R.universe),
        A_top5_vs_live_net=summary(R[f'A_{name}'] - R.live - COST),
        B_vs_live_gross=summary(R[f'B_{name}'] - R.live),
        B_vs_live_net=summary(R[f'B_{name}'] - R.live - COST*(1 - R[f'Bsame_{name}']/5)),
        B_avg_same_as_live=round(R[f'Bsame_{name}'].mean(), 2))
out['lasso_alpha'] = coefs.get('Lasso_alpha')
avg = lambda L: {NAMES.get(k[2:] if k.startswith('k_') else k, k): round(float(np.mean([x[k] for x in L])), 5) for k in L[0]}
out['lasso_coef_avg'] = dict(sorted(avg(coefs['Lasso']).items(), key=lambda kv: -abs(kv[1])))
out['ridge_coef_avg'] = dict(sorted(avg(coefs['Ridge']).items(), key=lambda kv: -abs(kv[1])))
out['rf_importance_avg'] = dict(sorted(avg(importances['RandomForest']).items(), key=lambda kv: -kv[1]))
R.to_csv(HERE/f'monthly-{PERIOD}.csv', index=False)
json.dump(out, open(HERE/f'result-{PERIOD}.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
