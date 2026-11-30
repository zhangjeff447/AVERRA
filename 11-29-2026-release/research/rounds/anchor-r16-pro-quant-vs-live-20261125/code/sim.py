"""R16：实盘量化（ANNUAL100_MOM5 + 风控）的单位净值复刻 + 专业量化改进版对比。
只读历史数据，不联网、不下单。按 replay.py（与实盘 parity 过的研究回放）的规则写：
  月初：合格股（收盘>MA50>MA200、动量分>0、价≥3、ADV≥2M）按动量分取前 5，各 20%；
  组合 63 日波动目标 25%（scale=min(1,.25/vol)）；每天前收 < MA200 卖出；
  单位净值较本轮高点回撤 10% → 次日开盘全部卖出并暂停；≥20 天、空仓、recovery≥5 后按 50%→75%→100% 分段恢复；
  前一日 VIX≥30 或 VXN≥35 当天不新买；10:00 执行，开盘缺口 ≤−7% 当天不买。
简化：不模拟每月入金/结算/分红到账时间（用含分红的复权价代替）；起始 1 元满仓资金。"""
import gzip, json, math, csv, sys
from datetime import datetime
from collections import defaultdict
import numpy as np, pandas as pd
from signals import features as live_features, choose, issuer_unique

D = json.load(gzip.open('HISTORY-EXTENDED.json.gz'))
P = D['prices']
CAL = sorted(P['BBG001S5N8V8']['all']); IDX = {x: i for i, x in enumerate(CAL)}
COHORT = {x['year']: {m['figi']: m['symbol'] for m in x['selected']} for x in D['frozen']['schedule']}
MEMBERS = {y: [dict(figi=f, symbol=s, cik=None) for f, s in v.items()] for y, v in COHORT.items()}
for y, rows in MEMBERS.items():
    src = {m['figi']: m for m in next(x for x in D['frozen']['schedule'] if x['year'] == y)['selected']}
    for r in rows: r.update(src[r['figi']])
RECOVERY = D['recovery']
MONTH_FIRST = {x['first'] for x in D['signals']}
EXEC = json.load(open('exec-1000.json'))
DAYS = [d for d in CAL if '2018-01-02' <= d <= '2026-10-30']

def index_close(name):
    out = {}
    for r in csv.DictReader(open(f'{name}.csv')):
        out[datetime.strptime(r['DATE'], '%m/%d/%Y').date().isoformat()] = float(r['CLOSE'])
    return out
VIX, VXN = index_close('VIX'), index_close('VXN')
STRESS = {d for d in DAYS if VIX.get(CAL[IDX[d]-1], 0) >= 30 or VXN.get(CAL[IDX[d]-1], 0) >= 35}

_feat_cache = {}
def live_vectors(day):
    """当日（用前一交易日数据）实盘口径的候选向量，按年份冻结名单。"""
    if day in _feat_cache: return _feat_cache[day]
    prior = CAL[IDX[day]-1]; vec = []
    for m in MEMBERS[day[:4]]:
        f, _ = live_features(P[m['figi']], CAL, prior)
        vec.append(dict(m, features=f or {}))
    _feat_cache[day] = vec
    return vec

def eligible_sorted(day):
    vec = live_vectors(day)
    return issuer_unique(sorted([v for v in vec if v['features'].get('eligible')],
                                key=lambda r: (-r['features']['score'], r['figi'])))

def vol_scale(day, figis, weights):
    off = IDX[day]; hist = CAL[max(0, off-64):off]
    if not figis: return 0.
    s = pd.DataFrame({f: [P[f]['split'][d]['c'] for d in hist] for f in figis}).pct_change().dropna()
    w = np.array(weights); vol = math.sqrt(max(0, float(w @ (s.cov()*252).to_numpy() @ w)))
    return min(1., .25/vol) if vol else 1.

def px(figi, day, k): return P[figi]['all'][day][k]

def run(select, bps=10, exposure=None, name='V0', live_exact=True):
    """select(day, held_figis) -> [(figi, weight)]；exposure(day) -> 0..1 乘在目标权重上（None=1）。"""
    cash = 1.; pos = {}; targets = {}; paused = False; pause_i = None; peak = 1.; unit = 1.
    stage = 1.; resume_i = None; month = None; month_sel = {}; pending = []; curve = []; events = []; turnover = 0.; held_months = []
    for i, day in enumerate(DAYS):
        off = IDX[day]; prior = CAL[off-1]
        # 退市/缺价：用前一天收盘价按原值转现金（只有极少数，记录）
        for f in list(pos):
            if day not in P[f]['all']:
                last = max(d for d in P[f]['all'] if d < day); cash += pos.pop(f)*px(f, last, 'c')
                targets.pop(f, None); events.append((day, 'MISSING_PRICE_EXIT', f))
        for x in list(pending):
            if x[0] <= day: cash += x[1]; pending.remove(x)
        def nav_open(): return cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'o') for f, q in pos.items())
        resumed = stage_changed = False
        streak = RECOVERY.get(day, 0)
        if paused and i - pause_i >= 20 and not pos and streak >= 5:
            paused = False; peak = unit; resumed = True; stage = .5; resume_i = i; events.append((day, 'RESUME'))
        if not paused and not resumed and stage < 1 and streak >= 5:
            nxt = .75 if stage == .5 and i - resume_i >= 5 else 1. if stage == .75 and i - resume_i >= 10 else stage
            if nxt > stage: stage = nxt; stage_changed = True
        if paused: targets = {}
        elif day in MONTH_FIRST or resumed or stage_changed or month != day[:7]:
            # 实盘（session_frame/daily_inputs）：篮子按月冻结，恢复或升档时只用新仓位比例重算同一篮子
            mf = next(d for d in CAL if d[:7] == day[:7])
            key = mf if live_exact else day
            if key not in month_sel: month_sel[key] = select(mf if live_exact else day, set(pos))
            sel = month_sel[key]
            figis = [f for f, _ in sel]; w = [x for _, x in sel]
            sc = vol_scale(day, figis, w) if figis else 0.
            ex = exposure(day) if exposure else 1.
            eq = nav_open(); targets = {}
            for f, x in sel:
                targets[f] = eq*x*sc*stage*ex/(px(f, day, 'o')*(1+bps/1e4))
            month = day[:7]; held_months.append((day, figis, sc*stage*ex))
        for f in list(pos):
            h = P[f]['split']; exp = CAL[max(0, off-200):off]
            if len(exp) == 200 and all(x in h for x in exp) and h[prior]['c'] < sum(h[x]['c'] for x in exp)/200:
                targets.pop(f, None)
        for f in sorted(pos):
            q = pos[f] - targets.get(f, 0.)
            if q <= 1e-9: continue
            amt = q*px(f, day, 'o')*(1-bps/1e4)
            if amt < 1e-4 and q < pos[f]-1e-9: continue
            turnover += amt; pos[f] -= q
            if live_exact:
                lag = 1 if day >= '2024-05-28' else 2
                pending.append((CAL[IDX[day]+lag], amt))
            else: cash += amt
            if pos[f] <= 1e-9: del pos[f]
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
                pc = P[f]['split'].get(prior, {}).get('c'); op = P[f]['split'][day]['o']
                if pc and op/pc - 1 <= -.07: continue
                q *= frac; amt = q*buy_px(f)
                if amt < 1e-4: continue
                pos[f] = pos.get(f, 0.) + q; cash -= amt; turnover += amt
        nav = cash + sum(x[1] for x in pending) + sum(q*px(f, day, 'c') for f, q in pos.items())
        unit = nav; peak = max(peak, unit)
        if not paused and unit <= .9*peak:
            paused = True; pause_i = i; events.append((day, 'PAUSE'))
        curve.append((day, unit, sum(q*px(f, day, 'c') for f, q in pos.items())/nav if nav else 0))
    c = pd.DataFrame(curve, columns=['day', 'nav', 'invested']).set_index('day')
    return dict(name=name, curve=c, events=events, turnover=turnover, held=held_months)

def metrics(curve, start, end):
    s = curve.nav[(curve.index >= start) & (curve.index <= end)]
    s = s/s.iloc[0]; r = s.pct_change().dropna()
    yrs = len(r)/252; cagr = s.iloc[-1]**(1/yrs) - 1
    dd = (s/s.cummax() - 1).min()
    m = s.groupby(s.index.str[:7]).last().pct_change().dropna()
    return dict(CAGR_pct=round(cagr*100, 2), maxDD_pct=round(dd*100, 2), Sharpe=round(r.mean()/r.std()*math.sqrt(252), 2),
                Calmar=round(cagr/abs(dd), 2) if dd < 0 else None, worst_month_pct=round(m.min()*100, 2),
                avg_invested=round(float(curve.invested[(curve.index >= start) & (curve.index <= end)].mean()), 2))

def live_select(day, held):
    el = eligible_sorted(day)[:5]
    w = min(.2, 1/len(el)) if el else 0
    return [(v['figi'], w) for v in el]

if __name__ == '__main__':
    r = run(live_select)
    # 与 replay（实盘 parity 过的研究回放）对比：单位净值、暂停日期
    rep = json.load(open('replay-full-1000-RESULT.json'))['cases']['10']
    u = 1.; prev = 0.; ru = []
    for x in rep['curve']:
        if prev + x['deposit'] > 0: u *= (x['nav'] + x['sweep'])/(prev + x['deposit'])
        prev = x['nav']; ru.append((x['day'], u))
    ru = pd.Series(dict(ru))
    mine = r['curve'].nav
    common = mine.index.intersection(ru.index)
    a = mine[common].groupby(common.str[:7]).last().pct_change().dropna()
    b = ru[common].groupby(common.str[:7]).last().pct_change().dropna()
    print('月收益相关系数（本复刻 vs replay）:', round(float(np.corrcoef(a, b)[0, 1]), 3))
    rp = {e['day'] for e in rep['risk_events'] if e['event'] == 'PAUSE'}
    mp = {d for d, e, *_ in r['events'] if e == 'PAUSE'}
    print('replay 暂停', len(rp), '本复刻暂停', len(mp), '同日', len(rp & mp))
    for nm, (s, e) in dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'), all=('2018-01-02', '2026-10-30')).items():
        print(nm, '本复刻', metrics(r['curve'], s, e), '| replay', metrics(pd.DataFrame(dict(nav=ru, invested=0.)), s, e))
