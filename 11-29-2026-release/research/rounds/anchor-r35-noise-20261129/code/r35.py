"""R35：配对平稳区块自助法 + CSCV 过度拟合概率。见 预注册.md。"""
import itertools, json
import numpy as np, pandas as pd

NAMES = ['实盘现行', 'R24 急跌10%当天卖', 'R24 跌破50日线卖', 'R24 卖出后补位', 'R24 持有8只', 'R24 每周复核',
         'R29 C1 宏观不亮时暂停线15%', 'R29 C2 恐慌不买只在宏观亮时', 'R29 取消恐慌不买', 'R30 宏观平静恐慌5天后恢复',
         'R32 Q1 上月末15:55换仓', 'R32 Q3 跌破200日线当天15:30卖', 'R34 卖出后次日可买回(旧实盘)']
DECIDED = {1: '不采用', 2: '不采用', 3: '不采用', 4: '不采用', 5: '不采用', 6: '不采用(待2027-10复查)', 7: '不采用',
           8: '不采用', 9: '不采用', 10: '不采用', 11: '不采用(独立检验未过)', 12: '已改回回测规则'}
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'), full=('2018-01-02', '2026-10-30'))
B, BLOCK = 5000, 63

nav = pd.concat([pd.read_csv(f'curve-{k:02d}.csv', index_col=0).nav.rename(k) for k in range(len(NAMES))], axis=1)
q = pd.read_csv('./research-workspace/r16/QQQ.csv', index_col='Date')['Adj Close']
q = q.reindex(nav.index).ffill()
ret = nav.pct_change().fillna(0.0)
qret = q.pct_change().fillna(0.0)


def stationary_idx(n, rng):
    idx = np.empty(n, dtype=int); i = rng.integers(n)
    for t in range(n):
        idx[t] = i
        i = rng.integers(n) if rng.random() < 1 / BLOCK else (i + 1) % n
    return idx


def stats(r):
    """r: (paths, days) daily returns → CAGR, maxDD, Calmar per path."""
    eq = np.cumprod(1 + r, axis=1)
    yrs = r.shape[1] / 252
    cagr = eq[:, -1] ** (1 / yrs) - 1
    dd = (eq / np.maximum.accumulate(eq, axis=1) - 1).min(axis=1)
    return cagr, dd, cagr / np.maximum(-dd, 1e-9)


rng = np.random.default_rng(20261129)
out = dict(method=dict(B=B, block=BLOCK), periods={})
for p, (lo, hi) in PER.items():
    R = ret.loc[lo:hi].values; Qr = qret.loc[lo:hi].values; n = len(R)
    idx = np.stack([stationary_idx(n, rng) for _ in range(B)])
    base_c, base_d, base_k = stats(R[:, 0][idx])
    qc, qd, qk = stats(Qr[idx])
    res = dict(base=dict(cagr_med=round(float(np.median(base_c)) * 100, 1), cagr_90=[round(float(x) * 100, 1) for x in np.percentile(base_c, [5, 95])],
                         dd_med=round(float(np.median(base_d)) * 100, 1), dd_90=[round(float(x) * 100, 1) for x in np.percentile(base_d, [5, 95])],
                         p_loss_period=round(float((base_c < 0).mean()) * 100, 1),
                         p_beats_qqq_cagr=round(float((base_c > qc).mean()) * 100, 1), p_beats_qqq_calmar=round(float((base_k > qk).mean()) * 100, 1),
                         qqq_cagr_med=round(float(np.median(qc)) * 100, 1), qqq_dd_med=round(float(np.median(qd)) * 100, 1)),
               rules={})
    for k in range(1, len(NAMES)):
        if np.allclose(R[:, k], R[:, 0]):
            res['rules'][NAMES[k]] = dict(identical_to_base=True); continue
        c, d, kk = stats(R[:, k][idx])
        res['rules'][NAMES[k]] = dict(
            d_cagr_med=round(float(np.median(c - base_c)) * 100, 2), d_cagr_90=[round(float(x) * 100, 2) for x in np.percentile(c - base_c, [5, 95])],
            d_dd_med=round(float(np.median(d - base_d)) * 100, 2), p_better_calmar=round(float((kk > base_k).mean()) * 100, 1),
            p_better_cagr=round(float((c > base_c).mean()) * 100, 1))
    out['periods'][p] = res

verdict = {}
for k in range(1, len(NAMES)):
    n = NAMES[k]
    if all(out['periods'][x]['rules'][n].get('identical_to_base') for x in ('dev', 'hold')):
        verdict[n] = dict(verdict='与实盘完全相同（这段历史里条件从未不同）', decided=DECIDED[k]); continue
    pd_, ph = (out['periods'][x]['rules'][n].get('p_better_calmar', 50.0) for x in ('dev', 'hold'))
    v = '噪声外确实更好' if pd_ >= 90 and ph >= 90 else '噪声外确实更差' if pd_ <= 10 and ph <= 10 else '分不出（在噪声内）'
    verdict[n] = dict(verdict=v, p_dev=pd_, p_hold=ph, decided=DECIDED[k])
out['verdict'] = verdict

# CSCV / PBO
M = ret.loc['2018-01-02':'2026-10-30'].values
S = 16; parts = np.array_split(np.arange(len(M)), S)
def sharpe(x): return x.mean(axis=0) / (x.std(axis=0) + 1e-12)
logits, best_names = [], {}
for combo in itertools.combinations(range(S), S // 2):
    ins = np.concatenate([parts[i] for i in combo]); oos = np.concatenate([parts[i] for i in range(S) if i not in combo])
    si, so = sharpe(M[ins]), sharpe(M[oos])
    b = int(np.argmax(si)); rank = (so < so[b]).sum() + 0.5 * ((so == so[b]).sum() - 1)
    w = (rank + 0.5) / len(so)   # 相对排名 (0,1)
    logits.append(np.log(w / (1 - w))); best_names[NAMES[b]] = best_names.get(NAMES[b], 0) + 1
logits = np.array(logits)
out['pbo'] = dict(combinations=len(logits), pbo=round(float((logits <= 0).mean()) * 100, 1),
                  insample_best_counts=dict(sorted(best_names.items(), key=lambda x: -x[1])))
json.dump(out, open('r35-result.json', 'w'), ensure_ascii=False, indent=1)
for p in ('dev', 'hold', 'full'):
    print(p, out['periods'][p]['base'])
for n, v in verdict.items(): print(n.ljust(26), v, out['periods']['full']['rules'][n])
print('PBO', out['pbo'])
