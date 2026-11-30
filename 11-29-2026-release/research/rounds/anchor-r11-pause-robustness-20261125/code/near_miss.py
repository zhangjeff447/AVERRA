"""R11-A：单位净值距暂停线的距离。冻结规则：收盘后 unit ≤ 0.9×周期峰值即暂停。
统计未暂停日的 unit/峰值 分布、‘差一点’（距离 ≤1pp）的独立回撤段数，以及实际暂停时越线的幅度。"""
import json, sys
from pathlib import Path
from common import run, HERE
out = {}
for c in ('10','50'):
    r = run(sys.argv[1] if len(sys.argv) > 1 else '/tmp/r11-base')['cases'][c]
    curve = [x for x in r['curve'] if x['nav'] > 0]
    ratios = [(x['day'], x['unit']/x['cycle_peak'], x['paused']) for x in curve]
    pauses = [e['day'] for e in r['risk_events'] if e['event'] == 'PAUSE']
    trig = [round((1 - ratio)*100, 2) for d, ratio, _ in ratios if d in pauses]
    # 未暂停日里，回撤在 8%–10% 之间的日子，按连续段合并
    episodes, cur = [], None
    for d, ratio, paused in ratios:
        if not paused and ratio <= .92:
            if cur is None: cur = dict(start=d, min_ratio=ratio, end=d)
            else: cur.update(end=d, min_ratio=min(cur['min_ratio'], ratio))
        elif cur is not None:
            episodes.append(cur); cur = None
    near = [e for e in episodes if e['min_ratio'] > .90]
    out[c] = dict(days=len(ratios), pauses=len(pauses), drawdown_at_trigger_pct=trig,
                  unpaused_days_dd_8_10=sum(1 for _, x, p in ratios if not p and .90 < x <= .92),
                  unpaused_days_dd_9_10=sum(1 for _, x, p in ratios if not p and .90 < x <= .91),
                  near_miss_episodes=[dict(start=e['start'], end=e['end'], max_dd_pct=round((1-e['min_ratio'])*100, 2)) for e in near])
(HERE/'near-miss.json').write_text(json.dumps(out, indent=1, ensure_ascii=False))
for c, v in out.items():
    print(c, 'pauses', v['pauses'], 'trigger dd%', v['drawdown_at_trigger_pct'])
    print('   unpaused days dd 8-10%:', v['unpaused_days_dd_8_10'], ' 9-10%:', v['unpaused_days_dd_9_10'])
    print('   near-miss episodes (max dd 8-10%):', [(e['start'], e['max_dd_pct']) for e in v['near_miss_episodes']])
