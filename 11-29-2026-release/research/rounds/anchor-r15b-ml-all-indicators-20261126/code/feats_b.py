"""R15B 新增 10 个指标（split 复权日线，只用当天收盘及以前）。"""
import json, numpy as np, pandas as pd
CAL = pd.Index(sorted(json.load(open('calendar.json'))))
d = pd.read_csv('sp500-daily.csv.gz')
def wilder(x, n): return x.ewm(alpha=1/n, adjust=False).mean()
def st(h, l, c, n=10, m=3):
    pc = c.shift(1); tr = pd.concat([h-l, (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1)
    atr = wilder(tr, n); hl2 = (h+l)/2; bu = (hl2+m*atr).to_numpy(); bl = (hl2-m*atr).to_numpy(); cc = c.to_numpy()
    fu, fl = bu.copy(), bl.copy(); dr = np.ones(len(cc)); line = np.full(len(cc), np.nan)
    for i in range(1, len(cc)):
        if np.isnan(bu[i]) or np.isnan(fu[i-1]) or np.isnan(cc[i]) or np.isnan(cc[i-1]):
            continue
        fu[i] = bu[i] if (bu[i] < fu[i-1] or cc[i-1] > fu[i-1]) else fu[i-1]
        fl[i] = bl[i] if (bl[i] > fl[i-1] or cc[i-1] < fl[i-1]) else fl[i-1]
        dr[i] = 1 if cc[i] > fu[i-1] else -1 if cc[i] < fl[i-1] else dr[i-1]
        line[i] = fl[i] if dr[i] == 1 else fu[i]
    return pd.Series(dr, index=c.index), pd.Series(line, index=c.index)
def slope(c, n):
    t = np.arange(n); tc = t - t.mean(); den = (tc**2).sum()
    return c.rolling(n).apply(lambda y: np.dot(tc, y)/den, raw=True)
out = []
for s, g in d.groupby('sym'):
    g = g.set_index('day').reindex(CAL)
    h, l, c = g.h.astype(float), g.l.astype(float), g.c.astype(float)
    if c.notna().sum() < 300: continue
    pc = c.shift(1); tr = pd.concat([h-l, (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1); atr = wilder(tr, 14)
    f = pd.DataFrame(index=CAL)
    dr, line = st(h, l, c); f['st_dir'] = dr; f['st_dist'] = c/line - 1
    for n in (20, 50, 100): f[f'sl{n}'] = slope(c, n)*n/atr
    f['sl50_chg'] = f.sl50 - f.sl50.shift(10)
    f['r2_50'] = c.rolling(50).corr(pd.Series(np.arange(len(c)), index=CAL))**2
    dl = c.diff(); up = wilder(dl.clip(lower=0), 14); dn = wilder((-dl).clip(lower=0), 14); f['rsi14'] = 100 - 100/(1 + up/dn)
    f['er20'] = (c - c.shift(20)).abs()/dl.abs().rolling(20).sum()
    f['atr_pct'] = atr/c
    f['sym'] = s; out.append(f[f.index >= '2019-01-01'])
F = pd.concat(out).rename_axis('day').reset_index()
F.to_csv('newfeats.csv.gz', index=False, float_format='%.6g', compression=dict(method='gzip', mtime=0))
print(F.shape, F.isna().mean().round(3).to_dict())
