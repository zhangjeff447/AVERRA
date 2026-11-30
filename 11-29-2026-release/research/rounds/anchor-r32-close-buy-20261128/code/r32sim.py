"""R24：单只股票月中爆雷的应对。基于 R23 复刻（冷却 30 天），只读历史数据。"""
import json, math, sys, time, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r16')
from sim import DAYS, CAL, IDX, P, RECOVERY, MONTH_FIRST, STRESS, EXEC, vol_scale, px, metrics, live_vectors
from signals import issuer_unique

def ranked(day):
    return issuer_unique(sorted([v for v in live_vectors(day) if v['features'].get('eligible')],
                                key=lambda r: (-r['features']['score'], r['figi'])))

def select(day, n=5):
    el = ranked(day)[:n]; w = min(1/n, 1/len(el)) if el else 0
    return [(v['figi'], w) for v in el]

def ret1(f, prior):
    h = P[f]['split']; j = IDX[prior]
    if j < 1 or prior not in h or CAL[j-1] not in h: return None
    return h[prior]['c']/h[CAL[j-1]]['c'] - 1

def ma(f, prior, k):
    h = P[f]['split']; exp = CAL[max(0, IDX[prior]-k+1):IDX[prior]+1]
    if len(exp) < k or not all(x in h for x in exp): return None
    return sum(h[x]['c'] for x in exp)/k

WEEK_FIRST = set()
for d in DAYS:
    j = IDX[d]
    if j == 0 or pd.Timestamp(CAL[j-1]).isocalendar()[:2] != pd.Timestamp(d).isocalendar()[:2]: WEEK_FIRST.add(d)

import json as _j
P1555 = _j.load(open('./research-workspace/r21/exec-p1555.json'))
PX = {'1555': P1555, '1530': _j.load(open('./research-workspace/r21/exec-p1530.json')), '1400': _j.load(open('./research-workspace/r21/exec-p1400.json'))}
def pat(f, d, t):
    x = PX[t].get(d, {}).get(f); return x['o1000'] if x and x.get('o1000') else P[f]['split'][d]['c']
def p1555(f, d):
    x = P1555.get(d, {}).get(f); return x['o1000'] if x and x.get('o1000') else P[f]['split'][d]['c']

def run(R=None, bps=10, noise_bp=0., seed=0, cool=30, probe=False):
    R = R or {}
    n = R.get('n', 5)
    rng = np.random.default_rng(seed); nz = lambda: 1 + (rng.normal(0, noise_bp/1e4) if noise_bp else 0.)
    cash = 1.; pos = {}; targets = {}; slotw = {}; banned = set(); below = {}; paused = False; pause_i = None; peak = 1.; unit = 1.
    pre = None; stage = 1.; resume_i = None; month = None; month_sel = {}; pending = []; curve = []; events = []; sc_m = 1.; refill_need = 0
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
            paused = False; peak = unit; resumed = True; stage = .5; resume_i = i
        if not paused and not resumed and stage < 1 and streak >= 5:
            nxt = .75 if stage == .5 and i - resume_i >= 5 else 1. if stage == .75 and i - resume_i >= 10 else stage
            if nxt > stage: stage = nxt; stage_changed = True
        if paused: targets = {}; slotw = {}
        elif (day in MONTH_FIRST and pre != day[:7]) or resumed or stage_changed or month != day[:7]:
            mf = next(d for d in CAL if d[:7] == day[:7])
            key = (mf, n)
            if key not in month_sel: month_sel[key] = select(mf, n)
            if month != day[:7]: banned = set(); below = {}
            sel = [(f, w) for f, w in month_sel[key] if f not in banned]
            figis = [f for f, _ in sel]; w = [x for _, x in sel]
            sc_m = vol_scale(day, figis, w) if figis else 0.
            eq = nav_open(); slotw = dict(sel)
            targets = {f: eq*x*sc_m*stage/(px(f, day, 'o')*(1+bps/1e4)) for f, x in sel if day in P[f]['all']}; month = day[:7]
        elif R.get('weekly') and day in WEEK_FIRST:
            top = [v['figi'] for v in ranked(day)]
            keep = set(top[:R['weekly']])
            drop = [f for f in list(targets) if f not in keep]
            for f in drop:
                targets.pop(f, None); events.append((day, 'WK_DROP', f))
            if drop:
                eq = nav_open(); ww = min(1/n, 1.)
                for f in [x for x in top[:n] if x not in targets and x not in banned][:len(drop)]:
                    targets[f] = eq*ww*sc_m*stage/(px(f, day, 'o')*(1+bps/1e4)); slotw[f] = ww; events.append((day, 'WK_ADD', f))
        exited = []
        for f in list(pos):
            h = P[f]['split']; exp = CAL[max(0, off-200):off]
            reason = None
            if len(exp) == 200 and all(x in h for x in exp) and h[prior]['c'] < sum(h[x]['c'] for x in exp)/200: reason = 'MA200'
            r1 = ret1(f, prior)
            if reason is None and R.get('crash') is not None and r1 is not None and r1 <= -R['crash']: reason = 'CRASH'
            if reason is None and R.get('ma50'):
                m50 = ma(f, prior, 50)
                below[f] = below.get(f, 0) + 1 if (m50 and h[prior]['c'] < m50) else 0
                if below[f] >= R['ma50']: reason = 'MA50'
            if probe and r1 is not None and r1 <= -.10 and f in targets:
                events.append((day, 'PROBE', f, r1, reason))
            if reason and f in targets:
                targets.pop(f, None); banned.add(f); exited.append(f); events.append((day, reason, f))
        if R.get('refill') and exited and not paused:
            eq = nav_open()
            for f0 in exited:
                cand = [v['figi'] for v in ranked(day) if v['figi'] not in targets and v['figi'] not in banned and v['figi'] not in pos]
                if not cand: break
                g = cand[0]; ww = slotw.get(f0, 1/n)
                targets[g] = eq*ww*sc_m*stage/(px(g, day, 'o')*(1+bps/1e4)); slotw[g] = ww; events.append((day, 'REFILL', g))
        for f in sorted(pos):
            q = pos[f] - targets.get(f, 0.)
            if q <= 1e-9: continue
            amt = q*px(f, day, 'o')*(1-bps/1e4)*nz()
            if amt < 1e-4 and q < pos[f]-1e-9: continue
            pos[f] -= q
            if pos[f] <= 1e-9: del pos[f]
            pending.append((CAL[IDX[day] + (1 if day >= '2024-05-28' else 2)], amt))
        if not paused and day not in STRESS:
            need = {f: max(0., q - pos.get(f, 0.)) for f, q in targets.items() if day in P[f]['all']}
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
        j_ = IDX[day]
        nxt = CAL[j_+1] if j_ + 1 < len(CAL) else None
        if R.get('q1') and nxt and nxt in MONTH_FIRST and not paused:
            mode = R['q1']
            if mode == 'close':
                sel = [(f, w) for f, w in select(nxt, n)]          # 用当天收盘数据（略有前视）
                price = lambda f: px(f, day, 'c')*(1 + 5/1e4)
            else:
                sel = [(f, w) for f, w in select(day, n)]          # 只用前一天收盘数据
                price = lambda f: p1555(f, day)*(1 + 2/1e4)
            sel = [(f, w) for f, w in sel if day in P[f]['split']]
            figis = [f for f, _ in sel]; w = [x for _, x in sel]
            sc_m = vol_scale(day, figis, w) if figis else 0.
            for f in sorted(pos):
                if f in dict(sel): continue
                sp = p1555(f, day) if mode != 'close' else px(f, day, 'c')
                amt = pos[f]*sp*(1 - bps/1e4)*nz(); del pos[f]
                pending.append((CAL[IDX[day] + (1 if day >= '2024-05-28' else 2)], amt))
            eq = cash + sum(x[1] for x in pending) + sum(q*(p1555(f, day) if mode != 'close' else px(f, day, 'c')) for f, q in pos.items())
            targets = {f: eq*x*sc_m*stage/(price(f)*(1 + bps/1e4)) for f, x in sel}
            slotw = dict(sel); banned = set(); below = {}; month = nxt[:7]; pre = nxt[:7]
            if day not in STRESS:
                need = {f: max(0., q - pos.get(f, 0.)) for f, q in targets.items()}
                total = sum(q*price(f)*(1 + bps/1e4) for f, q in need.items() if q > 0)
                frac = min(1., cash/total) if total > 0 else 0.
                for f, q in sorted(need.items()):
                    if q <= 0: continue
                    q *= frac; amt = q*price(f)*(1 + bps/1e4)*nz()
                    if amt < 1e-4: continue
                    pos[f] = pos.get(f, 0.) + q; cash -= amt
        if R.get('q3'):
            for f in list(pos):
                h = P[f]['split']; exp = CAL[max(0, j_-199):j_]
                if day in h and len(exp) == 199 and all(x in h for x in exp):
                    p = pat(f, day, R['q3'] if isinstance(R['q3'], str) else '1555'); m = (sum(h[x]['c'] for x in exp) + p)/200
                    if p < m and f in targets:
                        targets.pop(f, None); banned.add(f)
                        amt = pos.pop(f)*p*(1 - bps/1e4)*nz(); pending.append((CAL[j_ + (1 if day >= '2024-05-28' else 2)], amt))
        nav = cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'c') for f, q in pos.items())
        unit = nav; peak = max(peak, unit)
        if not paused and unit <= .9*peak: paused = True; pause_i = i; events.append((day, 'PAUSE'))
        curve.append((day, unit, sum(q*px(f, day, 'c') for f, q in pos.items())/nav if nav else 0, tuple(sorted(pos))))
    return dict(curve=pd.DataFrame(curve, columns=['day', 'nav', 'invested', 'held']).set_index('day'), events=events)

if __name__ == '__main__':
    t = time.time(); base = run(probe=True); print('base', round(time.time()-t, 1), 's')
    sys.path.insert(0, './research-workspace/r16'); from risk_sim import run_risk
    b = run_risk(cool=30)['curve'].nav; print('vs risk_sim(冷却30) 最大差异', float((base['curve'].nav/b - 1).abs().max()))
