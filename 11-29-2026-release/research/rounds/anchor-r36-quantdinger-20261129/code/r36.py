"""R36 B：按 QuantDinger 公开的检验口径（Claude 自写，不调用其代码）复核实盘规则。见 预注册.md。"""
import json, math
from statistics import NormalDist
import numpy as np, pandas as pd

N = NormalDist()
nav = {b: pd.read_csv(f'cost-{b}bp.csv', index_col=0).nav for b in (10, 15, 20, 30)}
base = nav[10]
r = base.pct_change().dropna().values
q = pd.read_csv('./research-workspace/r16/QQQ.csv', index_col='Date')['Adj Close'].reindex(base.index).ffill()
qr = q.pct_change().dropna().values


def dsr(x, trials):
    """Deflated Sharpe probability (Bailey & López de Prado 2014), per-period Sharpe, same form as the paper."""
    n = len(x); mu = x.mean(); sd = x.std()
    sr = mu / sd
    z = (x - mu) / sd; skew = (z ** 3).mean(); kurt = (z ** 4).mean()
    den = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr ** 2))
    if trials <= 1:
        bench = 0.0
    else:
        g = 0.5772156649
        se = den / math.sqrt(n - 1)
        bench = se * ((1 - g) * N.inv_cdf(1 - 1 / trials) + g * N.inv_cdf(1 - 1 / (trials * math.e)))
    stat = (sr - bench) * math.sqrt(n - 1) / den
    return dict(trials=trials, prob=round(N.cdf(stat), 4), sr_annual=round(sr * math.sqrt(252), 3),
                bench_annual=round(bench * math.sqrt(252), 3), skew=round(skew, 2), kurt=round(kurt, 1))


def fixed_block(x, paths, block, seed):
    rng = np.random.default_rng(seed); n = len(x)
    term, dd = [], []
    for _ in range(paths):
        starts = rng.integers(0, n, size=n // block + 1)
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel()[:n] % n
        eq = np.cumprod(1 + x[idx])
        term.append(eq[-1] - 1); dd.append((eq / np.maximum.accumulate(eq) - 1).min())
    term, dd = np.array(term), np.array(dd)
    return dict(block=block, loss_prob=round(float((term < 0).mean()) * 100, 2),
                terminal_p5=round(float(np.percentile(term, 5)) * 100, 1), terminal_p50=round(float(np.percentile(term, 50)) * 100, 1),
                dd_p50=round(float(np.percentile(dd, 50)) * 100, 1), dd_p5=round(float(np.percentile(dd, 5)) * 100, 1))


def cagr(s):
    yrs = (len(s) - 1) / 252
    return (s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1


out = {}
out['dsr'] = [dsr(r, t) for t in (13, 50, 150, 500)]
out['dsr_qqq_trials1'] = dsr(qr, 1)
# 盲测段：最后 15% 日期
cut = base.index[int(len(base) * .85)]
blind = base.loc[cut:]; qb = q.loc[cut:]
dev = base.loc[:cut]
sh = lambda s: float(s.pct_change().dropna().mean() / s.pct_change().dropna().std() * math.sqrt(252))
out['blind'] = dict(start=cut, end=base.index[-1], strategy_return=round((blind.iloc[-1] / blind.iloc[0] - 1) * 100, 1),
                    qqq_return=round((qb.iloc[-1] / qb.iloc[0] - 1) * 100, 1), strategy_sharpe=round(sh(blind), 2), qqq_sharpe=round(sh(qb), 2),
                    dev_sharpe=round(sh(dev), 2), decay_pct=round(max(0.0, (sh(dev) - sh(blind)) / max(abs(sh(dev)), .5)) * 100, 1),
                    strategy_maxdd=round(float((blind / blind.cummax() - 1).min()) * 100, 1))
adaptive = max(1, round(len(r) ** (1 / 3)))
out['bootstrap'] = [fixed_block(r, 5000, b, 991) for b in (min(5, adaptive), adaptive, 21, 63)]
out['cost_stress'] = {f'{m}x': round(cagr(nav[b]) * 100, 2) for m, b in (('1', 10), ('1.5', 15), ('2', 20), ('3', 30))}
# 综合评级（按其公式）
pbo = .727
checks = [1 - pbo, out['dsr'][2]['prob'], 1 - out['bootstrap'][0]['loss_prob'] / 100]
stressed_total = (nav[30].iloc[-1] / nav[30].iloc[0] - 1) * 100
checks.append(1 / (1 + math.exp(-stressed_total / 10)))
score = round(100 * sum(checks) / len(checks), 1)
out['grade'] = dict(score=score, grade='A' if score >= 80 else 'B' if score >= 65 else 'C' if score >= 50 else 'D',
                    components=dict(one_minus_pbo=round(checks[0], 3), dsr_150=checks[1], no_loss=round(checks[2], 3), cost3x=round(checks[3], 3)),
                    note='DSR 取 150 次试验档；PBO 取 R35 的 72.7%')
json.dump(out, open('r36-result.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
