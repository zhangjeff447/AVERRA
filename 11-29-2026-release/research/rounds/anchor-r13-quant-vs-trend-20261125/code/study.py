"""R13：量化 vs 简单 QQQ 规则（同入金、同划出、同成本）。规则与判定在运行前写定：
简单规则：
  S0 QQQ 买入持有；
  S1 QQQ 趋势：上一交易日 QQQ 复权收盘 > N 日均线才持有 QQQ，否则持现金；N = 150 / 200 / 250；切换在次日开盘，按成本档扣费。
配对：对 R11 的 24 个量化运行（6 个暂停阈值 × 4 种入金时序，实盘 10:00 口径），各用该运行逐日的入金与划出现金流重算简单规则。
判定：某档成本下，若某个 S1 变体在 24 组的期末中位数 ≥ 量化中位数，且回撤中位数 ≤ 量化中位数，
      则认为“简单趋势规则至少同样好”，量化在这一档没有额外价值。"""
import csv, json, sys
from pathlib import Path
from statistics import median
HERE = Path(__file__).resolve().parent
R11 = HERE.parent/'anchor-r11-pause-robustness-20261125'
rows = list(csv.DictReader(open(R11/'data'/'QQQ.csv')))
px = {r['Date']: dict(o=float(r['Open'])*float(r['Adj Close'])/float(r['Close']), c=float(r['Adj Close'])) for r in rows}
days_all = sorted(px)

def ma_signal(n):
    sig, closes = {}, []
    for i, d in enumerate(days_all):
        if len(closes) >= n: sig[d] = closes[-1] > sum(closes[-n:])/n   # 用到前一日为止的收盘
        closes.append(px[d]['c'])
    return sig

def simulate(curve, cost, n=None):
    sig = ma_signal(n) if n else None
    sh = cash = 0.; unit = peak = 1.; prev = 0.; dd = 0.; switches = 0
    for x in curve:
        d = x['day']; p = px[d]
        want = True if sig is None else sig.get(d, False)
        if not want and sh > 0:
            cash += sh*p['o']*(1-cost); sh = 0.; switches += 1
        cash += x['deposit']
        if want and cash > 0:
            sh += cash*(1-cost)/p['o']; cash = 0.; switches += (sig is not None and x['deposit'] == 0)
        if x['sweep']:
            need = x['sweep']
            take = min(cash, need); cash -= take; need -= take
            if need > 1e-9: sh -= need/(p['c']*(1-cost))
        v = sh*p['c'] + cash
        base = prev + x['deposit']
        if base > 0: unit *= (v + x['sweep'])/base
        prev = v; peak = max(peak, unit); dd = max(dd, 1-unit/peak)
    return dict(final=round(v, 2), max_dd=round(dd, 4))

def quant_dd(curve):
    unit = peak = 1.; prev = 0.; dd = 0.
    for x in curve:
        base = prev + x['deposit']
        if base > 0: unit *= (x['nav'] + x['sweep'])/base
        prev = x['nav']; peak = max(peak, unit); dd = max(dd, 1-unit/peak)
    return round(dd, 4)

tmp = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('/tmp/r11th')
out = {'10': [], '50': []}
for timing in ('standard', 'late_one', 'irregular', 'uneven'):
    for th in (0.08, 0.09, 0.1, 0.11, 0.12, 0.15):
        res = json.loads((tmp/f'{timing}-{th}'/'RESULT.json').read_text())
        for c in ('10', '50'):
            curve = res['cases'][c]['curve']; cost = int(c)/1e4
            row = dict(timing=timing, threshold=th, quant=dict(final=round(curve[-1]['nav'], 2), max_dd=quant_dd(curve)),
                       S0_QQQ=simulate(curve, cost))
            for n in (150, 200, 250): row[f'S1_MA{n}'] = simulate(curve, cost, n)
            out[c].append(row)
summary = {}
for c, rs in out.items():
    s = {}
    for k in ('quant', 'S0_QQQ', 'S1_MA150', 'S1_MA200', 'S1_MA250'):
        s[k] = dict(median_final=round(median(r[k]['final'] for r in rs), 2), median_dd=round(median(r[k]['max_dd'] for r in rs), 4),
                    min_final=round(min(r[k]['final'] for r in rs), 2), max_final=round(max(r[k]['final'] for r in rs), 2))
    q = s['quant']
    s['simple_at_least_as_good'] = [k for k in ('S1_MA150', 'S1_MA200', 'S1_MA250')
                                    if s[k]['median_final'] >= q['median_final'] and s[k]['median_dd'] <= q['median_dd']]
    summary[c] = s
(HERE/'results.json').write_text(json.dumps(dict(summary=summary, pairs=out), indent=1, ensure_ascii=False))
for c, s in summary.items():
    print(f'=== {c}bp')
    for k, v in s.items():
        if k != 'simple_at_least_as_good':
            print(f"  {k:9s} 期末中位 ${v['median_final']:>9,.0f}（${v['min_final']:,.0f}–${v['max_final']:,.0f}） 回撤中位 {v['median_dd']*100:5.1f}%")
    print('  至少同样好的简单规则:', s['simple_at_least_as_good'] or '无')
