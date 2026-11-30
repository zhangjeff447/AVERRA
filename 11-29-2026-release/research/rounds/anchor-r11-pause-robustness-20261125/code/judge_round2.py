"""R11 第二轮判定：按事先写定的标准，比较 C1/C2 与现行规则（single）。"""
import json
from pathlib import Path
from statistics import median
HERE = Path(__file__).resolve().parent
base_th = json.loads((HERE/'thresholds.json').read_text())
base_noise = [json.loads(l) for l in open(HERE/'day-noise.jsonl') if json.loads(l)['sigma_bp'] == 50.0]
r2 = json.loads((HERE/'round2.json').read_text())
qqq = json.loads((HERE/'qqq-benchmark.json').read_text())
def grid(rule, c):
    rows = base_th if rule == 'single' else [r for r in r2 if r['rule'] == rule and r['kind'] == 'threshold']
    return [r for r in rows if r['cost_bps'] == c]
def noise(rule, c):
    if rule == 'single': return [dict(final=r[str(c)]['final_nav'], max_dd=r[str(c)]['max_dd_unit'], pauses=r[str(c)]['pauses']) for r in base_noise]
    return [r for r in r2 if r['rule'] == rule and r['kind'] == 'noise' and r['cost_bps'] == c]
out = {}
for c in (10, 50):
    s = {}
    for rule in ('single', 'two_close', 'avg3'):
        g, n = grid(rule, c), noise(rule, c)
        assert len(g) == 24 and len(n) == 20, (rule, c, len(g), len(n))
        s[rule] = dict(grid_median_final=round(median(x['final'] for x in g), 2), grid_median_dd=round(median(x['max_dd'] for x in g), 4),
                       grid_min_final=round(min(x['final'] for x in g), 2), grid_max_final=round(max(x['final'] for x in g), 2),
                       grid_share_beat_qqq=round(sum(x['final'] > qqq[str(c)]['qqq_final'] for x in g)/len(g), 3),
                       noise_median_final=round(median(x['final'] for x in n), 2), noise_median_dd=round(median(x['max_dd'] for x in n), 4),
                       noise_p10_final=round(sorted(x['final'] for x in n)[2], 2),
                       at_10pct_standard=next((dict(final=x['final'], max_dd=x['max_dd'], pauses=x['pauses']) for x in g if x['timing'] == 'standard' and x['threshold'] == 0.10), None))
    for rule in ('two_close', 'avg3'):
        a, b = s[rule], s['single']
        s[rule]['passes'] = dict(grid_final=a['grid_median_final'] > b['grid_median_final'], grid_dd=a['grid_median_dd'] <= b['grid_median_dd'],
                                 noise_final=a['noise_median_final'] > b['noise_median_final'], noise_dd=a['noise_median_dd'] <= b['noise_median_dd'])
    out[str(c)] = s
verdict = {rule: all(all(out[c][rule]['passes'].values()) for c in ('10', '50')) for rule in ('two_close', 'avg3')}
res = dict(criteria='两档成本下同时满足：邻域(6阈值×4时序)期末中位数更高且回撤中位数不更高；整日冲击σ=50bp×20种子期末中位数更高且回撤中位数不更高',
           qqq_final={c: qqq[c]['qqq_final'] for c in qqq}, results=out, verdict=verdict)
(HERE/'round2-judgement.json').write_text(json.dumps(res, indent=1, ensure_ascii=False))
for c in ('10', '50'):
    print(f'=== {c}bp  (QQQ 同入金 ${qqq[c]["qqq_final"]:,.0f})')
    for rule, v in out[c].items():
        print(f"{rule:10s} 邻域中位 ${v['grid_median_final']:>9,.0f} 回撤{v['grid_median_dd']*100:5.1f}% 区间[{v['grid_min_final']:,.0f},{v['grid_max_final']:,.0f}] 胜QQQ {v['grid_share_beat_qqq']:.0%} | 冲击中位 ${v['noise_median_final']:>9,.0f} 回撤{v['noise_median_dd']*100:5.1f}% p10 ${v['noise_p10_final']:,.0f} | 10%std {v['at_10pct_standard']} {v.get('passes','')}")
print('判定', verdict)
