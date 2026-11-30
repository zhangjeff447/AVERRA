"""R33 第一阶段：QQQ 只买期权的模型回测（见 预注册.md）。只读历史数据。"""
import csv, datetime, json, math, sys
import numpy as np, pandas as pd

R22 = './research-workspace/r22'
y = json.load(open(f'{R22}/QQQ.json'))['chart']['result'][0]; q = y['indicators']['quote'][0]
a = pd.DataFrame(dict(c=q['close']), index=[datetime.datetime.fromtimestamp(t, datetime.UTC).strftime('%Y-%m-%d') for t in y['timestamp']])
b = pd.read_csv('./research-workspace/r16/QQQ.csv', index_col='Date')[['Close']]; b.columns = ['c']
m = pd.read_csv(f'{R22}/qqq-intraday-daily.csv', index_col='day')[['c']]
D = pd.concat([a[a.index <= '2012-12-31'], b[b.index > '2012-12-31'], m[m.index > b.index.max()]]).dropna()
D = D[~D.index.duplicated()].sort_index()
def cboe(p): return {datetime.datetime.strptime(r['DATE'], '%m/%d/%Y').strftime('%Y-%m-%d'): float(r['CLOSE']) for r in csv.DictReader(open(p))}
vxn = pd.Series(cboe('./research-workspace/r27/data/VXN-cboe-original.csv'))
yv = pd.read_csv('./research-workspace/r27/data/VXN-yahoo-daily.csv', index_col=0).iloc[:, 0]
vxn = pd.concat([yv[yv.index < vxn.index.min()], vxn]).sort_index()
rate = pd.read_csv('./research-workspace/r28/fred/DGS3MO.csv', index_col=0).iloc[:, 0]
rate = pd.to_numeric(rate, errors='coerce')
D['vxn'] = vxn.reindex(D.index).ffill(limit=3)
D['r'] = (rate.reindex(D.index).ffill() / 100).fillna(0.02)
D['ma200'] = D.c.rolling(200).mean()
D['hi252'] = D.c.rolling(252).max()
D['r20'] = D.c / D.c.shift(20) - 1
D['vxq'] = D.vxn.rolling(252).apply(lambda s: (s[-1] <= np.nanquantile(s, .2)) * 1.0, raw=True)
D = D[(D.index >= '2001-02-01')].dropna(subset=['vxn', 'ma200'])
dates = list(D.index); idx = {d: i for i, d in enumerate(dates)}
C, V, RT = D.c.values, D.vxn.values / 100, D.r.values
Q = 0.006
from math import erf, sqrt, log, exp
N = lambda x: 0.5 * (1 + erf(x / sqrt(2)))

def bs(S, K, T, r, sig, call):
    if T <= 0:
        return max(S - K, 0) if call else max(K - S, 0)
    d1 = (log(S / K) + (r - Q + sig * sig / 2) * T) / (sig * sqrt(T)); d2 = d1 - sig * sqrt(T)
    if call: return S * exp(-Q * T) * N(d1) - K * exp(-r * T) * N(d2)
    return K * exp(-r * T) * N(-d2) - S * exp(-Q * T) * N(-d1)

def iv(i, K, k):
    atm = k * V[i]; mult = min(1.8, max(0.6, 1 - 3 * log(K / C[i])))
    return atm * mult

def strike(S, mny, call):
    K = S * (1 + mny) if call else S * (1 - mny)
    step = 1.0 if S >= 25 else 0.5
    return round(K / step) * step

def cal_days(i, j):
    return (datetime.date.fromisoformat(dates[j]) - datetime.date.fromisoformat(dates[i])).days

def trade(i, dte, mny, call, exit_i, k, expiry_i=None):
    """Enter at close i with `dte` calendar days to expiry; exit at close exit_i (or expiry)."""
    S = C[i]; K = strike(S, mny, call)
    T0 = dte / 365
    p0 = bs(S, K, T0, RT[i], iv(i, K, k), call)
    left = (dte - cal_days(i, exit_i)) / 365
    if left <= 1e-9:
        p1 = max(C[exit_i] - K, 0) if call else max(K - C[exit_i], 0); spread1 = 0
    else:
        p1 = bs(C[exit_i], K, left, RT[exit_i], iv(exit_i, K, k), call); spread1 = max(.01, .025 * p1)
    buy = p0 + max(.01, .025 * p0) + .0005
    sell = max(p1 - spread1 - (.0005 if p1 > 0 else 0), 0)
    return dict(d=dates[i], x=dates[exit_i], S=S, K=K, p0=p0, cost=buy, R=sell / buy - 1,
                und=C[exit_i] / S - 1)

def first_of_month():
    out, last = [], None
    for i, d in enumerate(dates):
        if d[:7] != last: out.append(i); last = d[:7]
    return out

def forward_index(i, cal):
    """Index of last session with calendar date <= entry + cal days."""
    target = datetime.date.fromisoformat(dates[i]) + datetime.timedelta(days=cal)
    j = i
    while j + 1 < len(dates) and datetime.date.fromisoformat(dates[j + 1]) <= target: j += 1
    return j

def rules(k):
    R = {}
    fom = first_of_month()
    for mny in (0, .05):
        tag = 'ATM' if mny == 0 else '5%OTM'
        for call in (True, False):
            name = f"B0{'c' if call else 'p'} 30天{tag}"
            R[name] = [trade(i, 30, mny, call, forward_index(i, 25), k) for i in fom if forward_index(i, 25) < len(dates) - 1]
        R[f'S1 趋势看涨 30天{tag}'] = [trade(i, 30, mny, True, forward_index(i, 25), k) for i in fom
                                   if C[i] > D.ma200.iloc[i] and V[i] < .35 and forward_index(i, 25) < len(dates) - 1]
    def events(cond, hold_fn, cool=20):
        out, nxt = [], 0
        for i in range(1, len(dates)):
            if i >= nxt and cond(i):
                j = hold_fn(i)
                if j is None: break
                out.append((i, j)); nxt = i + cool
        return out
    ma, hi = D.ma200.values, D.hi252.values
    s2 = events(lambda i: V[i] >= .35 and V[i - 1] < .35 and C[i] / hi[i] - 1 <= -.10,
                lambda i: i + 40 if i + 40 < len(dates) else None)
    s3 = []
    for i, _ in events(lambda i: C[i] < ma[i] and C[i - 1] >= ma[i - 1], lambda i: i + 1 if i + 1 < len(dates) else None):
        j = i + 1
        while j < len(dates) - 1 and j < i + 40 and not C[j] > ma[j]: j += 1
        s3.append((i, j))
    s4 = events(lambda i: C[i] > ma[i] and D.vxq.iloc[i] == 1, lambda i: i + 30 if i + 30 < len(dates) else None)
    for mny in (0, .05):
        tag = 'ATM' if mny == 0 else '5%OTM'
        R[f'S2 恐慌反弹看涨 60天{tag}'] = [trade(i, 60, mny, True, j, k) for i, j in s2]
        R[f'S3 破位看跌 60天{tag}'] = [trade(i, 60, mny, False, j, k) for i, j in s3]
    R['S4 低波动看涨 60天ATM'] = [trade(i, 60, 0, True, j, k) for i, j in s4]
    # S5/S6 周一进，当周五到期（含节日：取该周最后一个交易日）
    mondays = [i for i in range(1, len(dates)) if datetime.date.fromisoformat(dates[i]).weekday() == 0]
    for mny in (0, .01):
        tag = 'ATM' if mny == 0 else '1%OTM'
        c5, p6 = [], []
        for i in mondays:
            j = i
            while j + 1 < len(dates) and datetime.date.fromisoformat(dates[j + 1]).isocalendar()[1] == datetime.date.fromisoformat(dates[i]).isocalendar()[1]: j += 1
            if j == i or j >= len(dates) - 1: continue
            dte = cal_days(i, j)
            if C[i] > ma[i] and D.r20.iloc[i] > 0: c5.append(trade(i, dte, mny, True, j, k))
            if C[i] < ma[i] and D.r20.iloc[i] < 0: p6.append(trade(i, dte, mny, False, j, k))
        R[f'S5 周度看涨 {tag}'] = c5; R[f'S6 周度看跌 {tag}'] = p6
    return R

def account(trades, frac=.2):
    eq = 1.0
    for t in sorted(trades, key=lambda t: t['d']):
        eq += eq * frac * t['R']
    return eq

def qqq_hold(p):
    lo, hi = ('2001-02-01', '2017-12-31') if p == 'dev' else ('2018-01-01', '2026-12-31')
    s = D.c[(D.index >= lo) & (D.index <= hi)]
    return s.iloc[-1] / s.iloc[0]

def summarize(R):
    rows = {}
    for name, ts in R.items():
        row = {}
        for p in ('dev', 'hold'):
            t = [x for x in ts if (x['d'] < '2018-01-01') == (p == 'dev')]
            r = np.array([x['R'] for x in t])
            if not len(r): row[p] = dict(n=0); continue
            rs = np.sort(r)
            row[p] = dict(n=len(r), mean=round(r.mean() * 100, 1), median=round(float(np.median(r)) * 100, 1),
                          win=round(float((r > 0).mean()) * 100, 1), zero=round(float((r <= -.95).mean()) * 100, 1),
                          mean_ex3=round(rs[:-3].mean() * 100, 1) if len(r) > 3 else None,
                          best=round(rs[-1] * 100), acct20=round(account(t), 3), acct10=round(account(t, .1), 3),
                          und=round(float(np.mean([x['und'] for x in t])) * 100, 2),
                          cost_med=round(float(np.median([x['cost'] for x in t]) / np.median([x['S'] for x in t]) * 100), 3))
        rows[name] = row
    return rows

if __name__ == '__main__':
    out = {}
    for k in (.85, .92, 1.0):
        R = rules(k)
        out[str(k)] = summarize(R)
        if k == .92:
            pd.DataFrame([dict(rule=n, **t) for n, ts in R.items() for t in ts]).to_csv('./research-workspace/r33/trades-k092.csv', index=False)
    out['qqq_hold'] = {p: round(qqq_hold(p), 3) for p in ('dev', 'hold')}
    out['range'] = [dates[0], dates[-1]]
    json.dump(out, open('./research-workspace/r33/r33-result.json', 'w'), ensure_ascii=False, indent=1)
    base = out['0.92']
    print('范围', out['range'], 'QQQ持有', out['qqq_hold'])
    for n, row in base.items():
        s = []
        for p in ('dev', 'hold'):
            v = row[p]
            if not v.get('n'): s.append(f'{p}: n0'); continue
            s.append(f"{p}: n{v['n']} 均{v['mean']:+.1f}% 中{v['median']:+.1f}% 胜{v['win']:.0f}% 归零{v['zero']:.0f}% 去3{v['mean_ex3']:+.1f}% 账户{v['acct20']:.2f}")
        hi = out['1.0'][n]
        s.append(f"IV1.0均 dev{hi['dev'].get('mean')} hold{hi['hold'].get('mean')}")
        print(n.ljust(22), ' | '.join(s))
