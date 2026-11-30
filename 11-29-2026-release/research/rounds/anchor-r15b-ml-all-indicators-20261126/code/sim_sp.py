"""R15B 第二部分：完整实盘规则，宇宙 = 当月 S&P 500 成分股。规则逐条照 risk_sim/实盘代码；
已知简化：raw=split（价≥3、成交额判断）、按开盘价成交（无逐只 10:00 价）。只读历史数据。"""
import sys, json, math, gzip, csv
from datetime import datetime
import numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r16')
from signals import features as live_features

CAL = sorted(json.load(open('calendar.json'))); IDX = {d: i for i, d in enumerate(CAL)}
IV = json.load(open('intervals.json'))['intervals']
H = json.load(gzip.open('./research-workspace/r16/HISTORY-EXTENDED.json.gz'))
RECOVERY = H['recovery']; del H
def idx_close(p):
    return {datetime.strptime(r['DATE'], '%m/%d/%Y').date().isoformat(): float(r['CLOSE']) for r in csv.DictReader(open(p))}
VIX, VXN = idx_close('./research-workspace/r16/VIX.csv'), idx_close('./research-workspace/r16/VXN.csv')
d = pd.read_csv('sp500-daily.csv.gz')
P = {}
for s, g in d.groupby('sym'):
    sp = {r.day: dict(o=r.o, h=r.h, l=r.l, c=r.c, v=r.v) for r in g.itertuples()}
    al = {r.day: dict(o=r.o_all, h=r.h_all, l=r.l_all, c=r.c_all) for r in g.itertuples()}
    P[s] = dict(split=sp, raw=sp, all=al)
del d
SAME = {'GOOG': 'GOOGL', 'FOXA': 'FOX', 'NWSA': 'NWS', 'DISCA': 'DISCK', 'DISCK': 'DISCK', 'UA': 'UAA', 'BRK.B': 'BRK-B'}
DAYS = [x for x in CAL if '2019-01-02' <= x <= '2026-10-30']
MONTH_FIRST = {}
for x in CAL: MONTH_FIRST.setdefault(x[:7], x)
STRESS = {x for x in DAYS if VIX.get(CAL[IDX[x]-1], 0) >= 30 or VXN.get(CAL[IDX[x]-1], 0) >= 35}

def members(day): return [s for s, ivs in IV.items() if s in P and any(a <= day < b for a, b in ivs)]

def px(s, day, k): return P[s]['all'][day][k]

_cache = {}
def eligible(day):
    if day in _cache: return _cache[day]
    prior = CAL[IDX[day]-1]; out = []
    for s in members(day):
        f, _ = live_features(P[s], CAL, prior)
        if f and f['eligible']: out.append((s, f['score']))
    out.sort(key=lambda x: (-x[1], x[0])); used = set(); res = []
    for s, sc in out:
        k = SAME.get(s, s)
        if k in used: continue
        used.add(k); res.append((s, sc))
    _cache[day] = res; return res

PRED = {}
for per in ('dev', 'hold'):
    p = pd.read_csv(f'preds-{per}.csv.gz')
    for r in p.itertuples(): PRED[(r.day, r.sym)] = r.p_M2

def select(day, mode):
    el = eligible(day); prior = CAL[IDX[day]-1]
    if mode == 'ML' and any((prior, s) in PRED for s, _ in el):
        el = sorted(el, key=lambda x: (-PRED.get((prior, x[0]), .5), x[0]))
    el = el[:5]; w = min(.2, 1/len(el)) if el else 0
    return [(s, w) for s, _ in el]

def vol_scale(day, ss, w):
    off = IDX[day]; hist = CAL[max(0, off-64):off]
    s = pd.DataFrame({x: [P[x]['split'][d]['c'] for d in hist] for x in ss}).pct_change().dropna()
    w = np.array(w); vol = math.sqrt(max(0, float(w @ (s.cov()*252).to_numpy() @ w)))
    return min(1., .25/vol) if vol else 1.

def run(mode, cool=20, bps=10, noise_bp=0., seed=0):
    rng = np.random.default_rng(seed); nz = lambda: 1 + (rng.normal(0, noise_bp/1e4) if noise_bp else 0.)
    cash = 1.; pos = {}; targets = {}; paused = False; pause_i = None; peak = 1.; unit = 1.
    stage = 1.; resume_i = None; month = None; month_sel = {}; pending = []; curve = []; events = []; picks = {}
    for i, day in enumerate(DAYS):
        off = IDX[day]; prior = CAL[off-1]
        for s in list(pos):
            if day not in P[s]['all']:
                last = max(x for x in P[s]['all'] if x < day); cash += pos.pop(s)*px(s, last, 'c'); targets.pop(s, None)
                events.append((day, 'DELIST_EXIT', s))
        for x in list(pending):
            if x[0] <= day: cash += x[1]; pending.remove(x)
        def nav_open(): return cash + sum(x[1] for x in pending) + sum(q*px(s, day, 'o') for s, q in pos.items())
        resumed = stage_changed = False; streak = RECOVERY.get(day, 0)
        if paused and i - pause_i >= cool and not pos and not pending and streak >= 5:
            paused = False; peak = unit; resumed = True; stage = .5; resume_i = i; events.append((day, 'RESUME'))
        if not paused and not resumed and stage < 1 and streak >= 5:
            nxt = .75 if stage == .5 and i - resume_i >= 5 else 1. if stage == .75 and i - resume_i >= 10 else stage
            if nxt > stage: stage = nxt; stage_changed = True
        if paused: targets = {}
        elif day == MONTH_FIRST[day[:7]] or resumed or stage_changed or month != day[:7]:
            mf = MONTH_FIRST[day[:7]]
            if mf not in month_sel: month_sel[mf] = select(mf, mode); picks[mf] = [s for s, _ in month_sel[mf]]
            sel = [(s, w) for s, w in month_sel[mf] if day in P[s]['all']]
            ss = [s for s, _ in sel]; w = [x for _, x in sel]
            sc = vol_scale(day, ss, w) if ss else 0.
            eq = nav_open(); targets = {s: eq*x*sc*stage/(px(s, day, 'o')*(1+bps/1e4)) for s, x in sel}
            month = day[:7]
        for s in list(pos):
            h = P[s]['split']; exp = CAL[max(0, off-200):off]
            if len(exp) == 200 and all(x in h for x in exp) and h[prior]['c'] < sum(h[x]['c'] for x in exp)/200:
                targets.pop(s, None)
        for s in sorted(pos):
            q = pos[s] - targets.get(s, 0.)
            if q <= 1e-9: continue
            amt = q*px(s, day, 'o')*(1-bps/1e4)*nz()
            if amt < 1e-4 and q < pos[s]-1e-9: continue
            pos[s] -= q
            if pos[s] <= 1e-9: del pos[s]
            pending.append((CAL[IDX[day] + (1 if day >= '2024-05-28' else 2)], amt))
        if not paused and day not in STRESS:
            need = {s: max(0., q - pos.get(s, 0.)) for s, q in targets.items()}
            total = sum(q*px(s, day, 'o')*(1+bps/1e4) for s, q in need.items() if q > 0)
            frac = min(1., cash/total) if total > 0 else 0.
            for s, q in sorted(need.items()):
                if q <= 0: continue
                pc = P[s]['split'].get(prior, {}).get('c'); op = P[s]['split'][day]['o']
                if pc and op/pc - 1 <= -.07: continue
                q *= frac; amt = q*px(s, day, 'o')*(1+bps/1e4)*nz()
                if amt < 1e-4: continue
                pos[s] = pos.get(s, 0.) + q; cash -= amt
        nav = cash + sum(x[1] for x in pending) + sum(q*px(s, day, 'c') for s, q in pos.items())
        unit = nav; peak = max(peak, unit)
        if not paused and unit <= .9*peak: paused = True; pause_i = i; events.append((day, 'PAUSE'))
        curve.append((day, unit, sum(q*px(s, day, 'c') for s, q in pos.items())/nav if nav else 0))
    c = pd.DataFrame(curve, columns=['day', 'nav', 'invested']).set_index('day')
    return dict(curve=c, events=events, picks=picks)
