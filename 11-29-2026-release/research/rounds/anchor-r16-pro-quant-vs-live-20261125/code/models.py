"""R16 预测模型部分：股票层特征（R15A 23 个 + Alpha158 风格 8 个）、滚动训练、市场状态模型。
输出 preds.pkl：{(day, figi): dict(p_meta, p_tail)}，regime：{day: p_down}，meta_base：{year: b}"""
import gzip, json, math, csv, pickle, warnings
from datetime import datetime
import numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import HistGradientBoostingClassifier
warnings.filterwarnings('ignore')

D = json.load(gzip.open('HISTORY-EXTENDED.json.gz'))
P = D['prices']
CAL = sorted(P['BBG001S5N8V8']['all']); CI = pd.Index(CAL); IDX = {x: i for i, x in enumerate(CAL)}
COHORT = {x['year']: set(m['figi'] for m in x['selected']) for x in D['frozen']['schedule']}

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
    # Alpha158 风格
    f['kmid5'] = ((c-o)/o).rolling(5).mean()
    f['rsv20'] = (c - l.rolling(20).min())/(h.rolling(20).max() - l.rolling(20).min())
    lc = np.log(c); t = np.arange(20); tc = t - t.mean()
    slope = lc.rolling(20).apply(lambda y: np.dot(tc, y - y.mean())/np.dot(tc, tc), raw=True)
    f['beta20'] = slope
    f['rsqr20'] = lc.rolling(20).corr(pd.Series(np.arange(len(lc)), index=CI))**2
    f['corr_pv20'] = c.rolling(20).corr(np.log(v + 1))
    f['cntp20'] = (r > 0).astype(float).rolling(20).mean()
    up = r.clip(lower=0); dn = (-r).clip(lower=0)
    f['sump20'] = up.rolling(20).sum()/(up.rolling(20).sum() + dn.rolling(20).sum())
    f['imax20'] = h.rolling(20).apply(lambda x: (19 - np.argmax(x))/20, raw=True)
    f['y21'] = o.shift(-22)/o.shift(-1) - 1
    f['figi'] = figi
    return f

FEATS = ['r1', 'r5', 'r21', 'r63', 'r126', 'mom6_1', 'mom12_1', 'mom_score', 'vol21', 'vol63', 'd_ma50', 'd_ma200', 'h52',
         'dv_ratio', 'log_dv60', 'udv50', 'cmf50', 'vcr', 'on21', 'id21', 'clv21', 'ts_rel', 'bigbuy21',
         'kmid5', 'rsv20', 'beta20', 'rsqr20', 'corr_pv20', 'cntp20', 'sump20', 'imax20']

if __name__ == '__main__':
    rows = []
    entry_year = pd.Series(CAL[1:] + ['9999-12-31'], index=CI).str[:4]
    for figi in P:
        f = frame(figi)
        keep = [figi in COHORT.get(y, ()) for y in entry_year]
        rows.append(f[keep & (f.index >= '2017-12-29')])
    df = pd.concat(rows).rename_axis('day').reset_index()
    df = df[df.mom12_1.notna() & df.vol63.notna()].copy()
    df['di'] = df.day.map(IDX)
    g = df.groupby('day')
    for f in FEATS: df['k_' + f] = g[f].rank(pct=True)
    df['mkt_r21'] = g['r21'].transform('mean'); df['mkt_vol21'] = g['vol21'].transform('mean')
    X = ['k_' + f for f in FEATS] + ['mkt_r21', 'mkt_vol21']
    df[X] = df[X].fillna(.5)
    df['trend_ok'] = (df.d_ma50 > 0) & (df.d_ma200 > df.d_ma50) & (df.mom_score > 0)
    df['primary'] = df.trend_ok & (df.k_mom_score >= .85)
    df['lab_up'] = (df.y21 > 0).astype(int)
    df['lab_tail'] = (g['y21'].rank(pct=True) > .8).astype(int)

    # 市场状态：QQQ + VIX + VXN
    q = pd.read_csv('QQQ.csv', index_col='Date'); q.index = q.index.astype(str)
    qc = q['Adj Close']; qo = q['Open']*q['Adj Close']/q['Close']
    def idx(name):
        out = {}
        for r in csv.DictReader(open(f'{name}.csv')):
            out[datetime.strptime(r['DATE'], '%m/%d/%Y').date().isoformat()] = float(r['CLOSE'])
        return pd.Series(out)
    vix = idx('VIX').reindex(q.index).ffill(); vxn = idx('VXN').reindex(q.index).ffill()
    lq = np.log(qc/qc.shift(1))
    M = pd.DataFrame(dict(q_r21=qc/qc.shift(21)-1, q_r63=qc/qc.shift(63)-1, q_dma200=qc/qc.rolling(200).mean()-1,
                          q_dma50=qc/qc.rolling(50).mean()-1, q_vol21=lq.rolling(21).std()*math.sqrt(252),
                          vix=vix, vix_chg21=vix/vix.shift(21)-1, vxn=vxn, vix_vs_rv=vix/100 - lq.rolling(21).std()*math.sqrt(252)))
    M['y'] = (qo.shift(-22)/qo.shift(-1) - 1 < 0).astype(float).where(qo.shift(-22).notna())
    M = M.dropna(subset=[c for c in M.columns if c != 'y'])
    MX = [c for c in M.columns if c != 'y']; mdays = list(M.index); midx = {d: i for i, d in enumerate(mdays)}

    preds = {}; regime = {}; base = {}; diag = {}
    for Y in range(2019, 2027):
        first = next(d for d in CAL if d >= f'{Y}-01-01'); cut = IDX[first] - 23
        tr = df[(df.di <= cut) & df.y21.notna()]
        te = df[(df.day >= CAL[IDX[first]-1]) & (df.day < f'{Y+1}-01-01')]
        # 元标签模型
        trp = tr[tr.primary]
        b = float(trp.lab_up.mean()); base[Y] = b
        m1 = HistGradientBoostingClassifier(max_depth=3, learning_rate=.05, max_iter=200, min_samples_leaf=100, random_state=0)
        m2 = make_pipeline(StandardScaler(), LogisticRegression(C=.5, max_iter=3000))
        m1.fit(trp[X], trp.lab_up); m2.fit(trp[X], trp.lab_up)
        p_meta = .5*m1.predict_proba(te[X])[:, 1] + .5*m2.predict_proba(te[X])[:, 1]
        # 尾部模型
        m3 = HistGradientBoostingClassifier(max_depth=3, learning_rate=.05, max_iter=300, min_samples_leaf=500, random_state=0)
        m3.fit(tr[X], tr.lab_tail); p_tail = m3.predict_proba(te[X])[:, 1]
        for (d, f), a, b2 in zip(zip(te.day, te.figi), p_meta, p_tail): preds[(d, f)] = dict(p_meta=float(a), p_tail=float(b2))
        # 市场模型
        mcut = midx[max(d for d in mdays if d < first)] - 22
        mtr = M.iloc[:mcut+1].dropna(subset=['y']); mtr = mtr[mtr.index >= '2012-01-01']
        mm = make_pipeline(StandardScaler(), LogisticRegression(C=.5, max_iter=3000)).fit(mtr[MX], mtr.y)
        mte = M[(M.index >= CAL[IDX[first]-1]) & (M.index < f'{Y+1}-01-01')]
        for d, p in zip(mte.index, mm.predict_proba(mte[MX])[:, 1]): regime[d] = float(p)
        diag[Y] = dict(train_rows=len(tr), primary_rows=len(trp), meta_base=round(b, 3), regime_train=len(mtr),
                       regime_base=round(float(mtr.y.mean()), 3))
        print(Y, diag[Y], flush=True)
    pickle.dump(dict(preds=preds, regime=regime, base=base, diag=diag), open('preds.pkl', 'wb'))
