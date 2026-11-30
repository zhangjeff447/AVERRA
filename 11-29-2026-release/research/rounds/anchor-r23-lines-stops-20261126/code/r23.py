"""R23：趋势线/通道/支撑阻力区 + 止盈止损，加在实盘复刻（冷却 30 天）上。只读历史数据。"""
import json, math, numpy as np, pandas as pd
from sim import DAYS, CAL, IDX, P, RECOVERY, MONTH_FIRST, STRESS, EXEC, vol_scale, px, metrics, live_select, live_vectors
from signals import issuer_unique
import trendlines as TL
CI = pd.Index(CAL); figs = list(P)
def frame(k): return pd.DataFrame({f: pd.Series({d: v[k] for d, v in P[f]['split'].items()}) for f in figs}).reindex(CI).astype(float)
O, Hh, Lw, C, V = (frame(k) for k in 'ohlcv')
LV = TL.levels(Hh, Lw, C)
ATR = np.maximum(Hh - Lw, np.maximum((Hh - C.shift()).abs(), (Lw - C.shift()).abs())).rolling(14).mean()
SUP = Lw.shift().rolling(20).quantile(.1); RES = Hh.shift().rolling(20).quantile(.9)
REJECT = (Hh > RES) & (C < RES) & (C < O)
IND = dict(sup_line=LV['support_line'], c60=LV['center60'], w60=LV['width60'], c20=LV['center20'], w20=LV['width20'],
           atr=ATR, zsup=SUP, zres=RES, reject=REJECT.astype(float), close=C)
def g(k, f, d):
    v = IND[k].at[d, f]; return None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)
print('指标完成', flush=True)

def make_rules(kind, **a):
    """返回 dict(stop=fn(f,prior,st)->bool, tp=fn(...)->bool, entry_ok=fn(f,prior)->bool, skip=fn(f,prior)->bool)"""
    R = {}
    if kind == 'SL1': R['stop'] = lambda f, d, st: st['cost'] and g('close', f, d) <= st['cost']*(1 - a['k'])
    if kind == 'SL2': R['stop'] = lambda f, d, st: (g('atr', f, d) or 0) and g('close', f, d) < st['peak'] - a['m']*g('atr', f, d)
    if kind == 'SL3': R['stop'] = lambda f, d, st: g('sup_line', f, d) is not None and g('atr', f, d) and g('close', f, d) < g('sup_line', f, d) - a['b']*g('atr', f, d)
    if kind == 'SL4': R['stop'] = lambda f, d, st: g(f"c{a['w']}", f, d) is not None and g('close', f, d) < g(f"c{a['w']}", f, d) - g(f"w{a['w']}", f, d)
    if kind == 'SL5': R['stop'] = lambda f, d, st: g('zsup', f, d) is not None and g('atr', f, d) and g('close', f, d) < g('zsup', f, d) - a['b']*g('atr', f, d)
    if kind == 'TP1': R['tp'] = lambda f, d, st: st['cost'] and g('close', f, d) >= st['cost']*(1 + a['k'])
    if kind == 'TP2': R['tp'] = lambda f, d, st: g(f"c{a['w']}", f, d) is not None and g('close', f, d) > g(f"c{a['w']}", f, d) + g(f"w{a['w']}", f, d)
    if kind == 'TP3': R['tp'] = lambda f, d, st: g('reject', f, d) == 1.
    if kind == 'EN1':
        R['entry_ok'] = lambda f, d: (g('c20', f, d) is not None and g('close', f, d) <= g('c20', f, d)) or \
            (g('zsup', f, d) is not None and g('atr', f, d) and g('close', f, d) - g('zsup', f, d) <= g('atr', f, d))
    if kind == 'EN2':
        R['skip'] = lambda f, d: (g('zres', f, d) is not None and g('atr', f, d) and 0 <= g('zres', f, d) - g('close', f, d) < .5*g('atr', f, d)) or \
            (g('c60', f, d) is not None and g('close', f, d) > g('c60', f, d) + g('w60', f, d))
    return R

def select(day, R):
    if 'skip' not in R: return live_select(day, set())
    prior = CAL[IDX[day]-1]
    el = issuer_unique(sorted([v for v in live_vectors(day) if v['features'].get('eligible')], key=lambda r: (-r['features']['score'], r['figi'])))
    el = [v for v in el if not R['skip'](v['figi'], prior)][:5]
    w = min(.2, 1/len(el)) if el else 0
    return [(v['figi'], w) for v in el]

def run(R, bps=10, noise_bp=0., seed=0, cool=30):
    rng = np.random.default_rng(seed); nz = lambda: 1 + (rng.normal(0, noise_bp/1e4) if noise_bp else 0.)
    cash = 1.; pos = {}; st = {}; targets = {}; base = {}; half = set(); banned = set(); paused = False; pause_i = None; peak = 1.; unit = 1.
    stage = 1.; resume_i = None; month = None; month_sel = {}; pending = []; curve = []; events = []; mstart = None
    for i, day in enumerate(DAYS):
        off = IDX[day]; prior = CAL[off-1]
        for f in list(pos):
            if day not in P[f]['all']:
                last = max(d for d in P[f]['all'] if d < day); cash += pos.pop(f)*px(f, last, 'c'); targets.pop(f, None); st.pop(f, None)
        for x in list(pending):
            if x[0] <= day: cash += x[1]; pending.remove(x)
        def nav_open(): return cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'o') for f, q in pos.items())
        resumed = stage_changed = False; streak = RECOVERY.get(day, 0)
        if paused and i - pause_i >= cool and not pos and not pending and streak >= 5:
            paused = False; peak = unit; resumed = True; stage = .5; resume_i = i
        if not paused and not resumed and stage < 1 and streak >= 5:
            nxt = .75 if stage == .5 and i - resume_i >= 5 else 1. if stage == .75 and i - resume_i >= 10 else stage
            if nxt > stage: stage = nxt; stage_changed = True
        if paused: targets = {}; base = {}
        elif day in MONTH_FIRST or resumed or stage_changed or month != day[:7]:
            mf = next(d for d in CAL if d[:7] == day[:7])
            if mf not in month_sel: month_sel[mf] = select(mf, R)
            if month != day[:7]: half = set(); banned = set(); mstart = i
            sel = [(f, w) for f, w in month_sel[mf] if f not in banned]
            figis = [f for f, _ in sel]; w = [x for _, x in sel]
            sc = vol_scale(day, figis, w) if figis else 0.
            eq = nav_open(); base = {f: eq*x*sc*stage/(px(f, day, 'o')*(1+bps/1e4)) for f, x in sel}
            targets = {f: base[f]*(.5 if f in half else 1.) for f in base}; month = day[:7]
        for f in list(pos):
            h = P[f]['split']; exp = CAL[max(0, off-200):off]
            ma_exit = len(exp) == 200 and all(x in h for x in exp) and h[prior]['c'] < sum(h[x]['c'] for x in exp)/200
            stop = 'stop' in R and f in st and R['stop'](f, prior, st[f])
            if ma_exit or stop:
                targets.pop(f, None); base.pop(f, None); banned.add(f)
                if stop: events.append((day, 'STOP', f))
            elif 'tp' in R and f in base and f not in half and f in st and R['tp'](f, prior, st[f]):
                half.add(f); targets[f] = base[f]*.5; events.append((day, 'TP', f))
        for f in sorted(pos):
            q = pos[f] - targets.get(f, 0.)
            if q <= 1e-9: continue
            amt = q*px(f, day, 'o')*(1-bps/1e4)*nz()
            if amt < 1e-4 and q < pos[f]-1e-9: continue
            pos[f] -= q
            if pos[f] <= 1e-9: del pos[f]; st.pop(f, None)
            pending.append((CAL[IDX[day] + (1 if day >= '2024-05-28' else 2)], amt))
        if not paused and day not in STRESS:
            need = {f: max(0., q - pos.get(f, 0.)) for f, q in targets.items() if day in P[f]['all']}
            if 'entry_ok' in R:     # 等回踩：未持有的新仓位，条件不满足且等待不足 10 天则今天不买
                need = {f: q for f, q in need.items() if f in pos or R['entry_ok'](f, prior) or (mstart is not None and i - mstart >= 10)}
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
                s = st.setdefault(f, dict(cost=0., qty=0., peak=0.))
                s['cost'] = (s['cost']*s['qty'] + op*q)/(s['qty'] + q); s['qty'] += q
                pos[f] = pos.get(f, 0.) + q; cash -= amt
        for f in pos:                      # 持仓以来最高收盘（split）
            if f in st and day in P[f]['split']: st[f]['peak'] = max(st[f]['peak'], P[f]['split'][day]['c'])
        nav = cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'c') for f, q in pos.items())
        unit = nav; peak = max(peak, unit)
        if not paused and unit <= .9*peak: paused = True; pause_i = i; events.append((day, 'PAUSE'))
        curve.append((day, unit, sum(q*px(f, day, 'c') for f, q in pos.items())/nav if nav else 0))
    return dict(curve=pd.DataFrame(curve, columns=['day', 'nav', 'invested']).set_index('day'), events=events)

RULES = {'L30 实盘现行': {},
 'SL1 固定止损10%': dict(kind='SL1', k=.10), 'SL1 7%': dict(kind='SL1', k=.07), 'SL1 15%': dict(kind='SL1', k=.15),
 'SL2 吊灯3ATR': dict(kind='SL2', m=3), 'SL2 2.5ATR': dict(kind='SL2', m=2.5), 'SL2 4ATR': dict(kind='SL2', m=4),
 'SL3 趋势线跌破0.5ATR': dict(kind='SL3', b=.5), 'SL3 0ATR': dict(kind='SL3', b=0), 'SL3 1ATR': dict(kind='SL3', b=1.),
 'SL4 60日通道下轨': dict(kind='SL4', w=60), 'SL4 20日通道下轨': dict(kind='SL4', w=20),
 'SL5 支撑区跌破0.5ATR': dict(kind='SL5', b=.5), 'SL5 1ATR': dict(kind='SL5', b=1.),
 'TP1 止盈20%减半': dict(kind='TP1', k=.20), 'TP1 15%': dict(kind='TP1', k=.15), 'TP1 30%': dict(kind='TP1', k=.30),
 'TP2 60日通道上轨减半': dict(kind='TP2', w=60), 'TP2 20日通道上轨': dict(kind='TP2', w=20),
 'TP3 阻力区回落减半': dict(kind='TP3'), 'EN1 等回踩买入': dict(kind='EN1'), 'EN2 避开阻力位': dict(kind='EN2')}
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
if __name__ == '__main__':
    from risk_sim import run_risk
    a = run({})['curve'].nav; b = run_risk(cool=30)['curve'].nav
    print('空规则 vs risk_sim(冷却30) 最大差异', float((a/b-1).abs().max()), flush=True)
    res = {}
    for name, rule in RULES.items():
        R = make_rules(**rule) if rule else {}
        out = {}
        for bps in (10, 50):
            rows = []
            for seed in range(6):
                r = run(R, bps=bps, noise_bp=10, seed=seed)
                m = {p: metrics(r['curve'], *se) for p, se in PER.items()}
                m['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE'); m['stops'] = sum(1 for e in r['events'] if e[1] == 'STOP'); m['tps'] = sum(1 for e in r['events'] if e[1] == 'TP')
                rows.append(m)
            out[bps] = rows
        res[name] = out
        md = lambda rows, p, k: float(np.median([x[p][k] for x in rows]))
        print(name, {p: (md(out[10], p, 'CAGR_pct'), md(out[10], p, 'maxDD_pct'), md(out[10], p, 'Calmar')) for p in PER},
              '触发', md(out[10], 'dev', 'stops') if False else int(np.median([x['stops'] + x['tps'] for x in out[10]])), flush=True)
    json.dump(res, open('r23-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
