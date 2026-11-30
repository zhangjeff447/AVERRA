"""R14 日线版：形态因子 vs 实盘 ANNUAL100_MOM5。只读历史数据，不下单。"""
import gzip, json, math, sys
from collections import defaultdict
import numpy as np
from signals import features, choose, issuer_unique, outcome, bootstrap_mean

d = json.load(gzip.open('data/HISTORY-EXTENDED.json.gz'))
P, aliases, terminal = d['prices'], d['aliases'], d['terminal']
cash_events = [x for x in terminal if x.get('currency') == 'USD']
CAL = sorted(P['BBG001S5N8V8']['all'])                      # AAPL 每个交易日都有
IDX = {x: i for i, x in enumerate(CAL)}
sched = {x['year']: x['selected'] for x in d['frozen']['schedule']}
FACT = ['H52', 'ACC', 'SMOOTH', 'TREND', 'UDV', 'CMF', 'TIGHT']

def extra(px, prior):
    i = IDX[prior]; days = CAL[i-252:i+1]
    s = px['split']
    if any(x not in s for x in days): return None
    c = np.array([s[x]['c'] for x in days]); h = np.array([s[x]['h'] for x in days])
    l = np.array([s[x]['l'] for x in days]); v = np.array([s[x]['v'] for x in days], float)
    r = np.diff(np.log(c))
    f = {}
    f['H52'] = c[-1] / h.max()
    f['ACC'] = (c[-1]/c[-64]-1) - (c[-64]/c[-127]-1)
    f['SMOOTH'] = -(np.sign(c[-1]/c[0]-1) * ((r < 0).mean() - (r > 0).mean()))
    y = np.log(c[-126:]); t = np.arange(126); b = np.polyfit(t, y, 1)
    resid = y - np.polyval(b, t); r2 = 1 - resid.var()/y.var()
    f['TREND'] = r2 * np.sign(b[0])
    up, dn = r[-50:] > 0, r[-50:] < 0; vv = v[-50:]
    f['UDV'] = vv[up].sum() / max(vv[dn].sum(), 1)
    rng = np.where(h[-50:] > l[-50:], h[-50:] - l[-50:], np.nan)
    clv = np.nan_to_num(((c[-50:]-l[-50:]) - (h[-50:]-c[-50:])) / rng)
    f['CMF'] = (clv*vv).sum() / vv.sum()
    f['TIGHT'] = -(r[-20:].std() / r[-100:].std())
    ma50 = c[-50:].mean(); ma50_10 = c[-60:-10].mean()
    f['_dd'] = c[-1]/h.max() - 1; f['_above50'] = c[-1] > ma50; f['_ma50up'] = ma50 > ma50_10
    return f

def ranks(vals):
    a = np.asarray(vals, float); o = a.argsort(kind='stable'); r = np.empty(len(a)); r[o] = np.arange(len(a))
    return r  # 0 = 最小

def spearman(x, y):
    return float(np.corrcoef(ranks(x), ranks(y))[0, 1])

rows = []; parity_bad = 0
for rec in d['signals']:
    first, prior, month = rec['first'], rec['prior'], rec['month']
    last = max(x for x in CAL if x[:7] == month)
    cohort = sched[month[:4]]
    vec = []
    for m in cohort:
        f, _ = features(P[m['figi']], CAL, prior)
        e = extra(P[m['figi']], prior) if f else None
        lab = outcome(P[m['figi']], first, last, cash_events, set(aliases.get(m['figi'], [m['symbol']])))
        vec.append(dict(m, features=f or {}, x=e, ret=lab['return_value']))
    base = choose(vec, 'MOM5')
    if [x['figi'] for x in base] != [x['figi'] for x in rec['selections']['ANNUAL100_MOM5']]:
        parity_bad += 1
    elig = issuer_unique(sorted([v for v in vec if v['features'].get('eligible') and v['x']],
                                key=lambda r: (-r['features']['score'], r['figi'])))
    allx = [v for v in vec if v['x'] and v['ret'] is not None]
    rows.append(dict(month=month, base=base, elig=elig, allx=allx, vec=vec))
print('实盘选股复现不一致的月份:', parity_bad, '/', len(rows))

def ret_of(sel, vec):
    m = {v['figi']: v['ret'] for v in vec}
    rs = [m[x['figi']] for x in sel]
    return None if any(r is None for r in rs) else float(np.mean(rs)) if rs else 0.0

def combo_key(group):
    rk = {}
    for f in ['H52', 'SMOOTH', 'UDV', 'TIGHT']:
        r = ranks([g['x'][f] for g in group])
        for g, q in zip(group, r): rk[g['figi']] = rk.get(g['figi'], 0) + q/len(group)
    return rk

def pick(elig, fac, top):
    group = elig[:top]
    if len(group) <= 5: return group
    if fac == 'COMBO':
        rk = combo_key(group); return sorted(group, key=lambda g: -rk[g['figi']])[:5]
    return sorted(group, key=lambda g: -g['x'][fac])[:5]

def period(m): return 'dev' if m < '2023-01' else 'hold'
out = {'parity_mismatch_months': parity_bad, 'ic': {}, 'swap': {}, 'bottom': {}}
# T1 IC
for fac in FACT + ['COMBO']:
    res = defaultdict(list)
    for r in rows:
        g = [v for v in r['elig'] if v['ret'] is not None]
        if len(g) < 8: continue
        xs = list(combo_key(g)[v['figi']] for v in g) if fac == 'COMBO' else [v['x'][fac] for v in g]
        res[period(r['month'])].append(spearman(xs, [v['ret'] for v in g]))
    out['ic'][fac] = {p: dict(months=len(a), mean=round(float(np.mean(a)), 4),
                              t=round(float(np.mean(a)/(np.std(a, ddof=1)/math.sqrt(len(a)))), 2))
                      for p, a in res.items()}
# T2 换选股
for fac in FACT + ['COMBO']:
    out['swap'][fac] = {}
    for top in (8, 10, 12):
        ex = defaultdict(list)
        for r in rows:
            b = ret_of(r['base'], r['vec']); s = ret_of(pick(r['elig'], fac, top), r['vec'])
            if b is None or s is None: continue
            ex[period(r['month'])].append(s - b)
        o = {}
        for p, a in ex.items():
            a = np.array(a); srt = np.sort(a)
            o[p] = dict(months=len(a), mean_pct=round(a.mean()*100, 3), drop_best_pct=round(srt[:-1].mean()*100, 3),
                        win=round(float((a > 0).mean()), 2))
            if top == 10: o[p]['boot'] = bootstrap_mean(list(a))
        out['swap'][fac][top] = o
# 基准：实盘前5 vs 宇宙等权
bx = defaultdict(list)
for r in rows:
    b = ret_of(r['base'], r['vec']); u = np.mean([v['ret'] for v in r['allx']])
    if b is not None: bx[period(r['month'])].append(b - u)
out['base_vs_universe_pct'] = {p: round(float(np.mean(a))*100, 3) for p, a in bx.items()}
# T3 筑底事件
ev = defaultdict(list)
for r in rows:
    u = np.mean([v['ret'] for v in r['allx']])
    for v in r['allx']:
        if v['features'].get('eligible'): continue
        x = v['x']
        if x['_dd'] <= -.20 and x['_above50'] and x['_ma50up'] and x['TIGHT'] > -1 and x['UDV'] > 1:
            ev[period(r['month'])].append((r['month'], v['symbol'], v['ret'] - u))
out['bottom'] = {p: dict(events=len(a), mean_excess_pct=round(float(np.mean([x[2] for x in a]))*100, 3),
                         win=round(float(np.mean([x[2] > 0 for x in a])), 2), months=len({x[0] for x in a}))
                 for p, a in ev.items()}
json.dump(out, open('result.json', 'w'), ensure_ascii=False, indent=1, default=float)
print(json.dumps({k: out[k] for k in ('ic', 'base_vs_universe_pct', 'bottom')}, ensure_ascii=False))
for fac, v in out['swap'].items():
    print(fac, {top: {p: (q['mean_pct'], q['drop_best_pct'], q['win']) for p, q in w.items()} for top, w in v.items()})
