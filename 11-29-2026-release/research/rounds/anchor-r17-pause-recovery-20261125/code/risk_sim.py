"""R17：实盘量化的"暂停 + 恢复"规则研究。选股、波动目标、MA200 卖出、VIX/VXN、结算等与 sim.run（实盘复刻）完全相同，
只把暂停/恢复部分参数化。默认参数 = 实盘。"""
import math
from sim import DAYS, CAL, IDX, P, RECOVERY, MONTH_FIRST, STRESS, EXEC, vol_scale, px, live_select, metrics, live_vectors
from signals import issuer_unique
import pandas as pd

LIVE = dict(th=.10, cool=20, req=5, stages=((0, .5), (5, .75), (10, 1.)), soft=None, peak='reset', flat=True, gate='G0', ma200_exit=True, block=frozenset())

GATES = {
    'G0': lambda f: f['close'] > f['ma50'] > f['ma200'] and f['score'] > 0,
    'G1': lambda f: f['close'] > f['ma200'] and f['score'] > 0,
    'G2': lambda f: f['ma50'] > f['ma200'] and f['close'] > f['ma200'] and f['score'] > 0,
    'G3': lambda f: f['close'] > f['ma50'] and f['close'] > f['ma200'] and f['score'] > 0,
    'G4': lambda f: f['score'] > 0, 'G5': lambda f: f['score'] > 0,
}

def gate_select(day, gate):
    if gate == 'G0': return live_select(day, set())
    ok = GATES[gate]
    el = issuer_unique(sorted([v for v in live_vectors(day) if v['features'] and ok(v['features'])],
                              key=lambda r: (-r['features']['score'], r['figi'])))[:5]
    w = min(.2, 1/len(el)) if el else 0
    return [(v['figi'], w) for v in el]

def run_risk(bps=10, start=0, noise_bp=0., seed=0, **kw):
    import numpy as np
    rng = np.random.default_rng(seed); nz = lambda: 1 + (rng.normal(0, noise_bp/1e4) if noise_bp else 0.)
    R = dict(LIVE, **kw)
    days = DAYS[start:]
    cash = 1.; pos = {}; targets = {}; paused = False; pause_i = None; peak = 1.; unit = 1.
    derisk = False; derisk_i = None
    stage = 1.; resume_i = None; month = None; month_sel = {}; pending = []; curve = []; events = []
    hist = []
    for i, day in enumerate(days):
        off = IDX[day]; prior = CAL[off-1]
        for f in list(pos):
            if day not in P[f]['all']:
                last = max(d for d in P[f]['all'] if d < day); cash += pos.pop(f)*px(f, last, 'c'); targets.pop(f, None)
        for x in list(pending):
            if x[0] <= day: cash += x[1]; pending.remove(x)
        def nav_open(): return cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'o') for f, q in pos.items())
        resumed = stage_changed = False
        streak = RECOVERY.get(day, 0)
        # 恢复
        if paused and i - pause_i >= R['cool'] and (not pos or not R['flat']) and not pending and streak >= R['req']:
            paused = False; derisk = False; peak = unit; resumed = True; stage = R['stages'][0][1]; resume_i = i
            events.append((day, 'RESUME'))
        elif derisk and not paused and i - derisk_i >= R['cool'] and streak >= R['req']:
            derisk = False; peak = unit; resume_i = i; events.append((day, 'DERISK_END'))
        if not paused and not resumed and not derisk and stage < 1 and streak >= R['req'] and resume_i is not None:
            nxt = stage
            for d_, s_ in R['stages']:
                if i - resume_i >= d_ and s_ > stage: nxt = s_; break
            if nxt > stage: stage = nxt; stage_changed = True
        if paused: targets = {}
        elif day in MONTH_FIRST or resumed or stage_changed or month != day[:7]:
            mf = next(d for d in CAL if d[:7] == day[:7])
            if mf not in month_sel: month_sel[mf] = gate_select(mf, R['gate'])
            sel = month_sel[mf]
            figis = [f for f, _ in sel]; w = [x for _, x in sel]
            sc = vol_scale(day, figis, w) if figis else 0.
            eq = nav_open(); targets = {}
            for f, x in sel: targets[f] = eq*x*sc*stage/(px(f, day, 'o')*(1+bps/1e4))
            month = day[:7]
        for f in list(pos):
            h = P[f]['split']; exp = CAL[max(0, off-200):off]
            if R['ma200_exit'] and len(exp) == 200 and all(x in h for x in exp) and h[prior]['c'] < sum(h[x]['c'] for x in exp)/200:
                targets.pop(f, None)
        for f in sorted(pos):
            q = pos[f] - targets.get(f, 0.)
            if q <= 1e-9: continue
            amt = q*px(f, day, 'o')*(1-bps/1e4)*nz()
            if amt < 1e-4 and q < pos[f]-1e-9: continue
            pos[f] -= q
            if pos[f] <= 1e-9: del pos[f]
            pending.append((CAL[IDX[day] + (1 if day >= '2024-05-28' else 2)], amt))
        if not paused and day not in STRESS and day not in R['block']:
            need = {f: max(0., q - pos.get(f, 0.)) for f, q in targets.items() if day in P[f]['all']}
            def buy_px(f):
                r = EXEC.get(day, {}).get(f)
                xr = r['o1000']/r['o0930'] if r and r.get('o0930') and r.get('o1000') else 1.
                return px(f, day, 'o')*xr*(1+bps/1e4)
            total = sum(q*buy_px(f) for f, q in need.items() if q > 0)
            frac = min(1., cash/total) if total > 0 else 0.
            for f, q in sorted(need.items()):
                if q <= 0: continue
                pc = P[f]['split'].get(prior, {}).get('c'); op = P[f]['split'][day]['o']
                if pc and op/pc - 1 <= -.07: continue
                q *= frac; amt = q*buy_px(f)*nz()
                if amt < 1e-4: continue
                pos[f] = pos.get(f, 0.) + q; cash -= amt
        nav = cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'c') for f, q in pos.items())
        unit = nav; hist.append(unit)
        peak = max(peak, unit) if R['peak'] == 'reset' else max(hist[-63:])
        dd = unit/peak - 1
        if not paused and R['th'] is not None:
            if R['soft'] and not derisk and dd <= -R['soft']:
                derisk = True; derisk_i = i; stage = min(stage, .5); stage_changed = True; month = None  # 次日按半仓重算
                events.append((day, 'DERISK'))
            if dd <= -R['th']:
                paused = True; pause_i = i; derisk = False; events.append((day, 'PAUSE'))
        curve.append((day, unit, sum(q*px(f, day, 'c') for f, q in pos.items())/nav if nav else 0))
    c = pd.DataFrame(curve, columns=['day', 'nav', 'invested']).set_index('day')
    return dict(curve=c, events=events)
