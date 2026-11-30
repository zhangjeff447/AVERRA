"""R12：核心 ETF 策略（Strategy B v2.0）在两段历史中的压力检验。不调参数。
- 状态机直接调用实盘同版 strategy_b.signals（QQQ 收盘）；新入金分配复刻 planner.core_envelope：
  按状态权重切分，再对低于底仓比例（VOO 15%、SMH 70%）的一边补到战略目标（20/80），防御状态不补 SMH。
- 入金：每周第一个交易日 $100，按当日开盘（复权）买入，单边 10bp。只买不卖（与核心规则一致）。
- 信号只用上一交易日收盘；首个可用信号之后才开始入金。
- 对照：固定 20/80、50/50、全 VOO、全 QQQ，同日同额。
- 2000–2012 用 SPY 代替 VOO；SMH 2011 年前为 HOLDRS 版本，Yahoo 序列已拼接。"""
import csv, json, math, sys
from datetime import date, datetime, timezone
from pathlib import Path
import pandas as pd
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from strategy_b.signals import signals
from strategy_b.policy import load_policy
POL = load_policy(HERE/'strategy_b'/'policy.json')
W = {s: {k: float(v) for k, v in POL['states'][s]['new_core_cash'].items()} for s in POL['states']}
FLOOR = {k: float(v) for k, v in POL['core_floor'].items()}; TARGET = {k: float(v) for k, v in POL['strategic_core_weights'].items()}
COST = 10/1e4; WEEKLY = 100.

def load_json(sym):
    d = json.load(open(HERE/'data'/f'{sym}.json'))['chart']['result'][0]
    q = d['indicators']['quote'][0]; adj = d['indicators']['adjclose'][0]['adjclose']; rows = {}
    for t, o, c, a in zip(d['timestamp'], q['open'], q['close'], adj):
        if None in (o, c, a) or c <= 0: continue
        day = datetime.fromtimestamp(t, timezone.utc).date().isoformat()
        rows[day] = dict(open=o*a/c, close=a, raw_close=c)
    return rows

def load_csv(sym):
    rows = {}
    for r in csv.DictReader(open(HERE/'data'/f'{sym}.csv')):
        c, a, o = float(r['Close']), float(r['Adj Close']), float(r['Open'])
        rows[r['Date']] = dict(open=o*a/c, close=a, raw_close=c)
    return rows

def envelope(budget, holdings, prices, state):
    first = budget*W[state]['VOO']; amt = {'VOO': first, 'SMH': budget-first}
    val = {s: holdings[s]*prices[s] for s in ('VOO', 'SMH')}; core = sum(val.values())
    for s in ('VOO', 'SMH'):
        if state == 'DEFENSIVE' and s == 'SMH' and POL.get('defensive_skip_smh_floor'): continue
        if core and val[s]/core < FLOOR[s]:
            need = max(0., (core+budget)*TARGET[s]-val[s])
            amt[s] = min(budget, max(amt[s], need)); amt[[x for x in ('VOO','SMH') if x != s][0]] = budget-amt[s]
    return amt

def simulate(px, qqq_raw_close, start, end):
    sig = signals(pd.Series(qqq_raw_close).sort_index(), POL['market'])
    sig = {pd.Timestamp(k).date().isoformat(): v for k, v in sig.items()}
    days = sorted(d for d in px['QQQ'] if start <= d <= end and all(d in px[s] for s in ('VOO','SMH','QQQ')))
    sig_days = sorted(sig)
    first_sig = sig_days[0]
    days = [d for d in days if d > first_sig]
    strategies = ('CoreB', 'Fixed20_80', 'Fixed50_50', 'VOO', 'QQQ', 'CoreB50_QQQ50')
    hold = {k: {'VOO': 0., 'SMH': 0., 'QQQ': 0.} for k in strategies}
    contributed = 0.; curve = []; prev_week = None; states = {}; prev_day = None
    import bisect
    for d in days:
        week = date.fromisoformat(d).isocalendar()[:2]
        if week != prev_week and prev_day is not None:
            i = bisect.bisect_left(sig_days, d) - 1
            state = sig[sig_days[i]].state; states[state] = states.get(state, 0) + 1
            prices = {s: px[s][prev_day]['close'] for s in ('VOO','SMH')}
            buys = {'CoreB': envelope(WEEKLY, hold['CoreB'], prices, state), 'Fixed20_80': {'VOO': 20., 'SMH': 80.},
                    'Fixed50_50': {'VOO': 50., 'SMH': 50.}, 'VOO': {'VOO': 100.}, 'QQQ': {'QQQ': 100.},
                    'CoreB50_QQQ50': {**envelope(WEEKLY/2, hold['CoreB50_QQQ50'], prices, state), 'QQQ': WEEKLY/2}}   # R12 事先写定的单一折中候选
            for k, b in buys.items():
                for s, amt in b.items():
                    hold[k][s] += amt*(1-COST)/px[s][d]['open']
            contributed += WEEKLY
        prev_week = week if prev_day is not None else prev_week
        if prev_day is None: prev_week = week
        prev_day = d
        curve.append(dict(day=d, contributed=contributed, **{k: sum(q*px[s][d]['close'] for s, q in h.items()) for k, h in hold.items()}))
    return curve, states

def metrics(curve, k):
    unit = peak = 1.; prev = 0.; prev_c = 0.; mdd = 0.; under = run = 0; worst_ratio = 1.; worst_day = None
    for r in curve:
        dep = r['contributed']-prev_c
        base = prev+dep
        if base > 0: unit *= r[k]/base
        prev, prev_c = r[k], r['contributed']
        peak = max(peak, unit); mdd = max(mdd, 1-unit/peak)
        if r['contributed'] > 0:
            ratio = r[k]/r['contributed']
            if ratio < worst_ratio: worst_ratio, worst_day = ratio, r['day']
            run = run+1 if ratio < 1 else 0; under = max(under, run)
    last = curve[-1]
    return dict(final=round(last[k], 2), contributed=round(last['contributed'], 2), multiple=round(last[k]/last['contributed'], 3),
                max_dd_time_weighted=round(mdd, 4), worst_value_vs_contributed=round(worst_ratio, 3), worst_day=worst_day,
                longest_underwater_sessions=under)

if __name__ == '__main__':
    out = {}
    old = {'QQQ': load_json('QQQ'), 'VOO': load_json('SPY'), 'SMH': load_json('SMH')}
    new = {'QQQ': load_csv('QQQ'), 'VOO': load_csv('VOO'), 'SMH': load_csv('SMH')}
    for name, px, start, end in (('2000-2012', old, '2000-01-01', '2012-12-31'), ('2015-2026', new, '2015-01-01', '2026-11-11')):
        raw = {pd.Timestamp(d): v['raw_close'] for d, v in px['QQQ'].items()}
        curve, states = simulate(px, raw, start, end)
        out[name] = dict(first=curve[0]['day'], last=curve[-1]['day'], weeks_by_state=states,
                         results={k: metrics(curve, k) for k in ('CoreB', 'Fixed20_80', 'Fixed50_50', 'VOO', 'QQQ', 'CoreB50_QQQ50')})
        yearly = {}
        for r in (r for r in curve if r['contributed'] > 0): yearly[r['day'][:4]] = {k: round(r[k]/r['contributed'], 3) for k in ('CoreB','Fixed50_50','VOO','QQQ')}
        out[name]['value_over_contributed_by_year_end'] = yearly
    (HERE/'results.json').write_text(json.dumps(out, indent=1, ensure_ascii=False))
    for name, v in out.items():
        print(f"=== {name} {v['first']}..{v['last']} 状态周数 {v['weeks_by_state']}")
        for k, m in v['results'].items():
            print(f"  {k:11s} 期末 ${m['final']:>10,.0f} / 投入 ${m['contributed']:,.0f} = {m['multiple']:.2f}x | 时间加权最大回撤 {m['max_dd_time_weighted']*100:5.1f}% | 最差 市值/投入 {m['worst_value_vs_contributed']:.2f} ({m['worst_day']}) | 最长亏本 {m['longest_underwater_sessions']} 交易日")
