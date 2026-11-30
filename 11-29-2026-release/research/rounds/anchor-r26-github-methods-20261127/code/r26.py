import json, sys, math, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r24'); sys.path.insert(0, './research-workspace/r16')
import r24
from r24 import run, P, CAL, IDX, metrics, ranked, live_vectors
from signals import issuer_unique
from scipy.cluster.hierarchy import linkage, leaves_list
from scipy.spatial.distance import squareform
Q = pd.read_csv('QQQ.csv', usecols=['Date', 'Adj Close']).set_index('Date')['Adj Close']
QR = Q.pct_change()
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))

def window(f, day):
    prior = CAL[IDX[day]-1]; j = IDX[prior]
    days = CAL[j-252:j-20]          # 12-1 月：t-252 .. t-21
    h = P[f]['split']
    if any(d not in h for d in days): return None, None
    c = np.array([h[d]['c'] for d in days]); r = c[1:]/c[:-1] - 1
    return r, days[1:]

def resid_score(f, day):
    r, ds = window(f, day)
    if r is None: return None
    m = QR.reindex(ds).to_numpy()
    if np.isnan(m).any(): return None
    b, a = np.polyfit(m, r, 1); e = r - (a + b*m)
    return e.sum()/e.std() if e.std() > 0 else None

def info_disc(f, day):
    r, _ = window(f, day)
    if r is None: return None
    pret = np.prod(1 + r) - 1
    return np.sign(pret)*((r < 0).mean() - (r > 0).mean())

def sel_resid(day, n=5):
    el = ranked(day)
    sc = [(resid_score(v['figi'], day), v['figi']) for v in el]
    sc = sorted([x for x in sc if x[0] is not None], key=lambda x: (-x[0], x[1]))[:n]
    w = min(1/n, 1/len(sc)) if sc else 0
    return [(f, w) for _, f in sc]

def sel_fip(top):
    def s(day, n=5):
        el = ranked(day)[:top]
        sc = sorted([(info_disc(v['figi'], day), i, v['figi']) for i, v in enumerate(el) if info_disc(v['figi'], day) is not None])[:n]
        w = min(1/n, 1/len(sc)) if sc else 0
        return [(f, w) for _, _, f in sc]
    return s

def hrp_weights(figis, day, cap=.30):
    hist = CAL[IDX[day]-64:IDX[day]]
    R = pd.DataFrame({f: [P[f]['split'][d]['c'] for d in hist] for f in figis}).pct_change().dropna()
    cov, cor = R.cov().to_numpy(), R.corr().to_numpy()
    dist = np.sqrt(np.clip((1 - cor)/2, 0, None)); np.fill_diagonal(dist, 0)
    order = list(leaves_list(linkage(squareform(dist, checks=False), 'single')))
    w = np.ones(len(figis))
    def cvar(ix):
        c = cov[np.ix_(ix, ix)]; iv = 1/np.diag(c); iv /= iv.sum(); return float(iv @ c @ iv)
    clusters = [order]
    while clusters:
        clusters = [c[i:j] for c in clusters for i, j in ((0, len(c)//2), (len(c)//2, len(c))) if len(c) > 1]
        for k in range(0, len(clusters), 2):
            a, b = clusters[k], clusters[k+1]; va, vb = cvar(a), cvar(b); al = 1 - va/(va + vb)
            w[a] *= al; w[b] *= 1 - al
    w = w/w.sum()
    for _ in range(10):
        over = w > cap
        if not over.any(): break
        extra = (w[over] - cap).sum(); w[over] = cap; w[~over] += extra*w[~over]/w[~over].sum()
    return dict(zip(figis, w))

def sel_hrp(day, n=5):
    base = [f for f, _ in r24.select.__wrapped__(day, n)] if hasattr(r24.select, '__wrapped__') else None
    el = [v['figi'] for v in ranked(day)[:n]]
    if len(el) < 2: return [(f, min(.2, 1/len(el))) for f in el]
    hw = hrp_weights(el, day); return [(f, float(hw[f])) for f in el]

ORIG = r24.select
VARIANTS = {'实盘现行': ORIG, 'M2 信息离散度 前15(主)': sel_fip(15), 'M2 前10': sel_fip(10), 'M2 前20': sel_fip(20),
            'M1 残差动量': sel_resid, 'M3 HRP权重': sel_hrp}
if __name__ == '__main__':
    res = {}
    for name, fn in VARIANTS.items():
        r24.select = fn
        out = {b: [] for b in (10, 50)}
        for b in out:
            for seed in range(6):
                r = run({}, bps=b, noise_bp=10, seed=seed)
                out[b].append({p: metrics(r['curve'], *se) for p, se in PER.items()})
        res[name] = out
        md = lambda rs, p, k: float(np.median([x[p][k] for x in rs]))
        print(name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER}, flush=True)
    r24.select = ORIG
    B = res['实盘现行']; md = lambda rs, p, k: float(np.median([x[p][k] for x in rs]))
    for name, out in res.items():
        if name == '实盘现行': continue
        ok = all(md(out[10], p, 'Calmar') > md(B[10], p, 'Calmar') and md(out[10], p, 'CAGR_pct') >= md(B[10], p, 'CAGR_pct') - 1
                 and md(out[10], p, 'maxDD_pct') >= md(B[10], p, 'maxDD_pct') - 1 for p in PER)
        seeds = sum(1 for a, b in zip(out[10], B[10]) if all(a[p]['Calmar'] > b[p]['Calmar'] for p in PER))
        b50 = all(md(out[50], p, 'Calmar') > md(B[50], p, 'Calmar') for p in PER)
        print('判定', name, '两段达标' if ok else '未过', '种子', seeds, '/6', '50bp', b50, [(md(out[50], p, 'Calmar')) for p in PER])
    json.dump(res, open('./research-workspace/r26/r26-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
