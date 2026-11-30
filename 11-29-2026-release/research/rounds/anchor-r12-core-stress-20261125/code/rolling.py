"""R12 补充：连续区间的滚动起点检验（描述性，不调参，决定已定为“核心不改”）。
数据：data/rh-daily.json（同一来源；VOO 上市前用 SPY 代替）。规则与 study.py 相同：每周 $100、开盘复权买入、单边 10bp、只买不卖。
从最早可用信号起，每季度第一个交易周作为一个起点，各持续 10 年（不足 10 年的起点不计），
比较核心 B、固定 20/80、50/50、全 VOO、全 QQQ 的期末/投入与“最差时 市值/投入”的分布。"""
import json, sys
from datetime import date
from pathlib import Path
from statistics import median
import pandas as pd
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study as S
from strategy_b.signals import signals
src = json.loads((HERE/'data'/(sys.argv[1] if len(sys.argv) > 1 else 'rh-daily.json')).read_text())
def series(sym): return {d: dict(open=x['adj']['o'], close=x['adj']['c'], raw_close=x['raw']['c']) for d, x in src.get(sym, {}).items() if 'adj' in x and 'raw' in x}
qqq, smh, spy, voo = series('QQQ'), series('SMH'), series('SPY'), series('VOO')
vlike = {**spy, **voo} if voo else spy                 # VOO 上市后用 VOO，之前用 SPY
px = {'QQQ': qqq, 'SMH': smh, 'VOO': vlike}
common = sorted(d for d in qqq if d in smh and d in vlike)
sig = signals(pd.Series({pd.Timestamp(d): qqq[d]['raw_close'] for d in sorted(qqq)}), S.POL['market'])
first_sig = min(pd.Timestamp(k).date().isoformat() for k in sig)
starts, seen = [], set()
for d in common:
    if d <= first_sig: continue
    q = (d[:4], (int(d[5:7])-1)//3)
    if q not in seen:
        seen.add(q)
        end = date.fromisoformat(d).replace(year=int(d[:4])+10).isoformat()
        if end <= common[-1]: starts.append((d, end))
rows = []
for start, end in starts:
    curve, _ = S.simulate(px, {pd.Timestamp(k): v['raw_close'] for k, v in qqq.items()}, start, end)
    rows.append(dict(start=start, end=end, **{k: S.metrics(curve, k) for k in ('CoreB', 'Fixed20_80', 'Fixed50_50', 'VOO', 'QQQ', 'CoreB50_QQQ50')}))
summ = {}
for k in ('CoreB', 'Fixed20_80', 'Fixed50_50', 'VOO', 'QQQ', 'CoreB50_QQQ50'):
    m = sorted(r[k]['multiple'] for r in rows); w = sorted(r[k]['worst_value_vs_contributed'] for r in rows)
    summ[k] = dict(n=len(m), multiple_p10=m[len(m)//10], multiple_median=median(m), multiple_max=m[-1],
                   worst_ratio_p10=w[len(w)//10], worst_ratio_median=median(w),
                   coreB_beats_this_share=None if k == 'CoreB' else round(sum(r['CoreB']['multiple'] > r[k]['multiple'] for r in rows)/len(rows), 3))
(HERE/'rolling.json').write_text(json.dumps(dict(source=sys.argv[1] if len(sys.argv) > 1 else 'rh-daily.json', data_range=[common[0], common[-1]],
                                                 starts=len(rows), summary=summ, rows=rows), indent=1, ensure_ascii=False))
print(f'数据 {common[0]} 至 {common[-1]}，10 年滚动起点 {len(rows)} 个（{rows[0]["start"] if rows else "-"} 至 {rows[-1]["start"] if rows else "-"}）')
for k, v in summ.items():
    extra = '' if v['coreB_beats_this_share'] is None else f"｜核心B胜出比例 {v['coreB_beats_this_share']:.0%}"
    print(f"  {k:11s} 期末/投入 p10 {v['multiple_p10']:.2f} 中位 {v['multiple_median']:.2f} 最高 {v['multiple_max']:.2f}｜最差时 市值/投入 p10 {v['worst_ratio_p10']:.2f} 中位 {v['worst_ratio_median']:.2f}{extra}")
