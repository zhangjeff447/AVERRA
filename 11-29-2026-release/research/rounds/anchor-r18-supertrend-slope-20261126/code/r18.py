"""R18：SuperTrend / RSI / 效率系数 / 均线斜率 规则，加在实盘复刻（risk_sim 同口径）上逐条测试。只读历史数据。"""
import json, math, sys
import numpy as np, pandas as pd
from sim import DAYS, CAL, IDX, P, RECOVERY, MONTH_FIRST, STRESS, EXEC, vol_scale, px, metrics, eligible_sorted

CI = pd.Index(CAL)

def wilder(x, n): return x.ewm(alpha=1/n, adjust=False).mean()

def supertrend(h, l, c, n, m):
    pc = c.shift(1)
    tr = pd.concat([h-l, (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1)
    atr = wilder(tr, n); hl2 = (h+l)/2
    bu, bl = (hl2 + m*atr).to_numpy(), (hl2 - m*atr).to_numpy(); cc = c.to_numpy()
    fu, fl = bu.copy(), bl.copy(); d = np.ones(len(cc))
    for i in range(1, len(cc)):
        if np.isnan(bu[i]) or np.isnan(fu[i-1]):
            continue
        fu[i] = bu[i] if (bu[i] < fu[i-1] or cc[i-1] > fu[i-1]) else fu[i-1]
        fl[i] = bl[i] if (bl[i] > fl[i-1] or cc[i-1] < fl[i-1]) else fl[i-1]
        d[i] = 1 if cc[i] > fu[i-1] else -1 if cc[i] < fl[i-1] else d[i-1]
    return pd.Series(d, index=c.index)

def reg_slope(c, n):
    t = np.arange(n); tc = t - t.mean(); den = (tc**2).sum()
    s = c.rolling(n).apply(lambda y: np.dot(tc, y)/den, raw=True)
    r2 = c.rolling(n).corr(pd.Series(np.arange(len(c)), index=c.index))**2
    return s, r2

IND = {}
for f in P:
    a = pd.DataFrame.from_dict(P[f]['split'], orient='index').reindex(CI)
    h, l, c = a.h.astype(float), a.l.astype(float), a.c.astype(float)
    if c.notna().sum() < 300: continue
    pc = c.shift(1); tr = pd.concat([h-l, (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1); atr14 = wilder(tr, 14)
    d = {}
    for (n, m) in ((10, 3), (10, 2), (10, 4), (20, 3)): d[f'st{n}_{m}'] = supertrend(h, l, c, n, m)
    dl = c.diff(); up = wilder(dl.clip(lower=0), 14); dn = wilder((-dl).clip(lower=0), 14)
    d['rsi'] = 100 - 100/(1 + up/dn)
    d['er20'] = (c - c.shift(20)).abs()/dl.abs().rolling(20).sum()
    for n in (20, 50, 100):
        s, r2 = reg_slope(c, n); d[f'sl{n}'] = s*n/atr14
        if n == 50: d['r2_50'] = r2
    d['sl50_10'] = d['sl50'].shift(10)
    d['decay'] = (d['sl50'] < d['sl50_10']).astype(float).rolling(10).sum()
    IND[f] = pd.DataFrame(d).to_dict('index')
print('指标完成', len(IND), flush=True)

def ind(f, day, k):
    r = IND.get(f, {}).get(day)
    return None if r is None else r.get(k)

# 2018 年全部合格股的斜率中位数（开发期前定死）
vals = []
for day in [d for d in sorted(MONTH_FIRST) if d < '2019-01-01']:
    prior = CAL[IDX[day]-1]
    for v in eligible_sorted(day):
        x = ind(v['figi'], prior, 'sl50')
        if x is not None and math.isfinite(x): vals.append(x)
SL_TH = float(np.median(vals)); print('斜率阈值(2018 合格股中位数)', round(SL_TH, 2), flush=True)

def make(rule):
    """返回 (entry_ok, weight_mult, extra_exit, replace_ma200, half_rule)"""
    kind = rule.get('kind')
    def entry_ok(f, prior):
        if kind == 'st_entry': return ind(f, prior, 'st10_3') == 1
        if kind == 'er_entry': x = ind(f, prior, 'er20'); return x is not None and x >= rule['th']
        if kind == 'sl_entry':
            a, b = ind(f, prior, 'sl50'), ind(f, prior, 'sl50_10'); return a is not None and b is not None and a > 0 and a > b
        if kind == 'r2_entry': x = ind(f, prior, 'r2_50'); return x is not None and x >= rule['th']
        return True
    def wmult(f, prior):
        if kind == 'sl_size':
            x = ind(f, prior, 'sl50'); return 0. if x is None or not math.isfinite(x) else min(1., max(0., x/SL_TH))
        return 1.
    def extra_exit(f, prior):
        if kind in ('st_exit', 'st_replace'): return ind(f, prior, rule['key']) == -1
        if kind == 'sl_exit': x = ind(f, prior, rule['key']); return x is not None and x < 0
        return False
    def half(f, prior, state):
        if kind == 'rsi_half':
            x = ind(f, prior, 'rsi')
            if x is None: return state
            if x > rule['th']: return True
            if x < 50: return False
            return state
        if kind == 'sl_decay':
            x = ind(f, prior, 'decay'); a = ind(f, prior, 'sl50')
            return True if (x is not None and a is not None and a > 0 and x >= 10) else state
        return False
    return entry_ok, wmult, extra_exit, kind == 'st_replace', kind in ('rsi_half', 'sl_decay')

def select(day, entry_ok, wmult):
    prior = CAL[IDX[day]-1]
    el = [v for v in eligible_sorted(day) if entry_ok(v['figi'], prior)][:5]
    w = min(.2, 1/len(el)) if el else 0
    return [(v['figi'], w*wmult(v['figi'], prior)) for v in el]

def run_rule(rule, bps=10, noise_bp=0., seed=0, cool=20):
    entry_ok, wmult, extra_exit, replace_ma200, use_half = make(rule)
    rng = np.random.default_rng(seed); nz = lambda: 1 + (rng.normal(0, noise_bp/1e4) if noise_bp else 0.)
    cash = 1.; pos = {}; targets = {}; base_t = {}; halfst = {}; paused = False; pause_i = None; peak = 1.; unit = 1.
    stage = 1.; resume_i = None; month = None; month_sel = {}; pending = []; curve = []; events = []
    for i, day in enumerate(DAYS):
        off = IDX[day]; prior = CAL[off-1]
        for f in list(pos):
            if day not in P[f]['all']:
                last = max(d for d in P[f]['all'] if d < day); cash += pos.pop(f)*px(f, last, 'c'); targets.pop(f, None)
        for x in list(pending):
            if x[0] <= day: cash += x[1]; pending.remove(x)
        def nav_open(): return cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'o') for f, q in pos.items())
        resumed = stage_changed = False; streak = RECOVERY.get(day, 0)
        if paused and i - pause_i >= cool and not pos and not pending and streak >= 5:
            paused = False; peak = unit; resumed = True; stage = .5; resume_i = i; events.append((day, 'RESUME'))
        if not paused and not resumed and stage < 1 and streak >= 5:
            nxt = .75 if stage == .5 and i - resume_i >= 5 else 1. if stage == .75 and i - resume_i >= 10 else stage
            if nxt > stage: stage = nxt; stage_changed = True
        if paused: targets = {}; base_t = {}
        elif day in MONTH_FIRST or resumed or stage_changed or month != day[:7]:
            mf = next(d for d in CAL if d[:7] == day[:7])
            if mf not in month_sel: month_sel[mf] = select(mf, entry_ok, wmult)
            sel = month_sel[mf]; figis = [f for f, _ in sel]; w = [x for _, x in sel]
            sc = vol_scale(day, figis, w) if figis and sum(w) > 0 else 0.
            eq = nav_open(); base_t = {}
            for f, x in sel:
                if x > 0: base_t[f] = eq*x*sc*stage/(px(f, day, 'o')*(1+bps/1e4))
            if month != day[:7]: halfst = {}
            targets = dict(base_t); month = day[:7]
        # 每日出场 / 减半
        for f in list(targets):
            if f not in pos and f not in base_t: continue
            h = P[f]['split']; exp = CAL[max(0, off-200):off]
            ma_exit = len(exp) == 200 and all(x in h for x in exp) and h[prior]['c'] < sum(h[x]['c'] for x in exp)/200
            if f in pos and ((ma_exit and not replace_ma200) or extra_exit(f, prior)):
                targets.pop(f, None); base_t.pop(f, None); continue
            if use_half and f in base_t:
                halfst[f] = make_half(rule, f, prior, halfst.get(f, False))
                targets[f] = base_t[f]*(.5 if halfst[f] else 1.)
        for f in sorted(pos):
            q = pos[f] - targets.get(f, 0.)
            if q <= 1e-9: continue
            amt = q*px(f, day, 'o')*(1-bps/1e4)*nz()
            if amt < 1e-4 and q < pos[f]-1e-9: continue
            pos[f] -= q
            if pos[f] <= 1e-9: del pos[f]
            pending.append((CAL[IDX[day] + (1 if day >= '2024-05-28' else 2)], amt))
        if not paused and day not in STRESS:
            need = {f: max(0., q - pos.get(f, 0.)) for f, q in targets.items()}
            def buy_px(f):
                r = EXEC.get(day, {}).get(f)
                xr = r['o1000']/r['o0930'] if r and r.get('o0930') and r.get('o1000') else 1.
                return px(f, day, 'o')*xr*(1+bps/1e4)
            total = sum(q*buy_px(f) for f, q in need.items() if q > 0)
            frac = min(1., cash/total) if total > 0 else 0.
            for f, q in sorted(need.items()):
                if q <= 0: continue
                pc_ = P[f]['split'].get(prior, {}).get('c'); op = P[f]['split'][day]['o']
                if pc_ and op/pc_ - 1 <= -.07: continue
                q *= frac; amt = q*buy_px(f)*nz()
                if amt < 1e-4: continue
                pos[f] = pos.get(f, 0.) + q; cash -= amt
        nav = cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'c') for f, q in pos.items())
        unit = nav; peak = max(peak, unit)
        if not paused and unit <= .9*peak: paused = True; pause_i = i; events.append((day, 'PAUSE'))
        curve.append((day, unit, sum(q*px(f, day, 'c') for f, q in pos.items())/nav if nav else 0))
    c = pd.DataFrame(curve, columns=['day', 'nav', 'invested']).set_index('day')
    return dict(curve=c, events=events)

def make_half(rule, f, prior, state): return make(rule)[4] and _half(rule, f, prior, state)
def _half(rule, f, prior, state):
    kind = rule['kind']
    if kind == 'rsi_half':
        x = ind(f, prior, 'rsi')
        if x is None: return state
        return True if x > rule['th'] else False if x < 50 else state
    if kind == 'sl_decay':
        x = ind(f, prior, 'decay'); a = ind(f, prior, 'sl50')
        return True if (x is not None and a is not None and a > 0 and x >= 10) else state
    return False

RULES = {
    'L 实盘现行': {},
    'ST-出场 10×3': dict(kind='st_exit', key='st10_3'), 'ST-出场 10×2': dict(kind='st_exit', key='st10_2'),
    'ST-出场 10×4': dict(kind='st_exit', key='st10_4'), 'ST-出场 20×3': dict(kind='st_exit', key='st20_3'),
    'ST-替代MA200': dict(kind='st_replace', key='st10_3'), 'ST-入场': dict(kind='st_entry'),
    'RSI-减半 80': dict(kind='rsi_half', th=80), 'RSI-减半 75': dict(kind='rsi_half', th=75), 'RSI-减半 85': dict(kind='rsi_half', th=85),
    'ER-入场 0.3': dict(kind='er_entry', th=.3), 'ER-入场 0.2': dict(kind='er_entry', th=.2), 'ER-入场 0.4': dict(kind='er_entry', th=.4),
    'SL-入场': dict(kind='sl_entry'), 'SL-R² 0.5': dict(kind='r2_entry', th=.5), 'SL-R² 0.4': dict(kind='r2_entry', th=.4),
    'SL-R² 0.6': dict(kind='r2_entry', th=.6), 'SL-仓位': dict(kind='sl_size'),
    'SL-出场 N50': dict(kind='sl_exit', key='sl50'), 'SL-出场 N20': dict(kind='sl_exit', key='sl20'), 'SL-出场 N100': dict(kind='sl_exit', key='sl100'),
    'SL-衰减止盈': dict(kind='sl_decay'),
}
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))

if __name__ == '__main__':
    # 先确认空规则与 R17 实盘复刻逐日一致
    from risk_sim import run_risk
    a = run_rule({})['curve'].nav; b = run_risk()['curve'].nav
    print('空规则 vs 实盘复刻 最大差异', float((a/b-1).abs().max()), flush=True)
    res = {}
    for name, rule in RULES.items():
        out = {}
        for bps in (10, 50):
            rows = []
            for seed in range(6):
                r = run_rule(rule, bps=bps, noise_bp=10, seed=seed)
                m = {p: metrics(r['curve'], *se) for p, se in PER.items()}; m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
                rows.append(m)
            out[bps] = rows
        res[name] = out
        md = lambda rows, p, k: float(np.median([x[p][k] for x in rows]))
        print(name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER}, flush=True)
    json.dump(res, open('r18-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
