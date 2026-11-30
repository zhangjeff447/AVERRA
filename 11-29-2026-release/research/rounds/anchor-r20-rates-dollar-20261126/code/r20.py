"""R20：美债收益率 / 美元指数 作为"不新买"条件，加在实盘复刻上（按预注册）。"""
import json, sys, numpy as np, pandas as pd
from risk_sim import run_risk
from sim import metrics, DAYS, CAL, IDX
FD = sys.argv[1] if len(sys.argv) > 1 else 'fred'
def fred(sid):
    d = pd.read_csv(f'{FD}/{sid}.csv'); d.columns = ['date', 'v']
    d['v'] = pd.to_numeric(d.v, errors='coerce'); return d.dropna().set_index('date').v
import os
y10, y2 = fred('DGS10'), fred('DGS2')
USD_SRC = 'DTWEXBGS' if os.path.exists(f'{FD}/DTWEXBGS.csv') else 'UUP'
usd = fred(USD_SRC); print('美元数据来源', USD_SRC, flush=True)
q = pd.read_csv('QQQ.csv', index_col='Date').Close; q.index = q.index.astype(str)
qma = q.rolling(50).mean()
def asof(s, day): s = s[s.index <= day]; return s if len(s) else None
cal = pd.Index(CAL)
def known_yield(day):   # 前一交易日之前一天及更早
    k = CAL[IDX[day]-2]; return y10[y10.index <= k], y2[y2.index <= k]
def known_usd(day):
    if USD_SRC == 'UUP': k = CAL[IDX[day]-2]
    else: k = (pd.Timestamp(day) - pd.Timedelta(days=7)).strftime('%Y-%m-%d')
    return usd[usd.index <= k]
feat = {}
for day in DAYS:
    prior = CAL[IDX[day]-1]
    a, b = known_yield(day); u = known_usd(day)
    f = {}
    f['qqq_weak'] = prior in q.index and q[prior] < qma[prior]
    f['dy10'] = a.iloc[-1] - a.iloc[-22] if len(a) > 22 else np.nan
    f['curve'] = a.iloc[-1] - b.iloc[-1] if len(a) and len(b) else np.nan
    f['usd_above'] = len(u) > 50 and u.iloc[-1] > u.iloc[-50:].mean()
    f['usd_chg'] = u.iloc[-1]/u.iloc[-22] - 1 if len(u) > 22 else np.nan
    feat[day] = f
def days_where(fn): return frozenset(d for d, f in feat.items() if fn(f))
rate = lambda th: (lambda f: f['dy10'] >= th)
dollar = lambda th: (lambda f: f['usd_above'] and f['usd_chg'] >= th)
inv = lambda f: f['curve'] < 0
RULES = {
 'C1 QQQ弱+利率急升 0.40': lambda f: f['qqq_weak'] and rate(.40)(f),
 'C1 邻居 0.30': lambda f: f['qqq_weak'] and rate(.30)(f), 'C1 邻居 0.50': lambda f: f['qqq_weak'] and rate(.50)(f),
 'C2 QQQ弱+美元急涨 2%': lambda f: f['qqq_weak'] and dollar(.02)(f),
 'C2 邻居 1.5%': lambda f: f['qqq_weak'] and dollar(.015)(f), 'C2 邻居 3%': lambda f: f['qqq_weak'] and dollar(.03)(f),
 'C3 QQQ弱+利率急升+美元急涨': lambda f: f['qqq_weak'] and rate(.40)(f) and dollar(.02)(f),
 'C4 QQQ弱+曲线倒挂': lambda f: f['qqq_weak'] and inv(f),
 'S1 利率急升 0.40': rate(.40), 'S2 曲线倒挂': inv, 'S3 美元在50日线上方': lambda f: f['usd_above'],
}
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
res = {}
for cool in (20, 30):
    for name, fn in [('对照 实盘', None)] + list(RULES.items()):
        block = days_where(fn) if fn else frozenset()
        out = {'block_days': len(block), 'block_days_dev': sum(1 for d in block if d <= PER['dev'][1] and d >= PER['dev'][0]),
               'block_days_hold': sum(1 for d in block if d >= PER['hold'][0])}
        for bps in (10, 50):
            rows = []
            for seed in range(6):
                r = run_risk(bps=bps, noise_bp=10, seed=seed, cool=cool, block=block)
                m = {p: metrics(r['curve'], *se) for p, se in PER.items()}; m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE'); rows.append(m)
            out[bps] = rows
        res[f'{name}|{cool}'] = out
        md = lambda rows, p, k: float(np.median([x[p][k] for x in rows]))
        print(cool, name, '触发日', out['block_days_dev'], out['block_days_hold'], {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER}, flush=True)
json.dump(res, open('r20-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
