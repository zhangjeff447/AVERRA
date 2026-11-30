"""把三段数据按每日涨跌幅连成一条连续序列（不插值）：
  A 2000–2012：Yahoo（stress-data）比例复权含分红价（VOO 用 SPY 代替）；
  B 2013–2014：Robinhood 原始价（QQQ/SMH/SPY 这两年无拆合股；VOO 2013-10-24 有 1:2 合股，故 B 段用 SPY；不含分红，约少 1–2%/年）；
  C 2015–2026：Yahoo CSV 比例复权含分红价（VOO 为真实 VOO）。
Robinhood 的 adjustment_type='all' 是减法调整，早年出现负价，不使用（错题 Q47）。
输出 data/chained-daily.json，格式与 rolling.py 输入相同：{sym:{day:{adj:{o,c}, raw:{o,c}}}}，raw 为拆股调整价格指数（用于状态机）。"""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); import study as S
rh = json.loads((HERE/'data'/'rh-daily.json').read_text())
def rh_raw(sym, lo, hi): return {d: dict(open=x['raw']['o'], close=x['raw']['c'], raw_close=x['raw']['c']) for d, x in rh[sym].items() if lo <= d <= hi and 'raw' in x}
segs = {'QQQ': (S.load_json('QQQ'), rh_raw('QQQ', '2013-01-01', '2014-12-31'), S.load_csv('QQQ')),
        'SMH': (S.load_json('SMH'), rh_raw('SMH', '2013-01-01', '2014-12-31'), S.load_csv('SMH')),
        'VOO': (S.load_json('SPY'), rh_raw('SPY', '2013-01-01', '2014-12-31'), S.load_csv('VOO'))}   # VOO 2013-10-24 有 1:2 合股，B 段用 SPY
out, report = {}, {}
for sym, (A, B, C) in segs.items():
    rows = sorted([(d, 'A', v) for d, v in A.items() if d <= '2012-12-31'] + [(d, 'B', v) for d, v in B.items()] +
                  [(d, 'C', v) for d, v in C.items() if d >= '2015-01-01'])
    tr = px = None; prev = None; series = {}; joins = []
    for d, seg, v in rows:
        if v['close'] <= 0 or v['open'] <= 0 or v['raw_close'] <= 0: raise SystemExit(f'{sym} {d} 非正价格')
        if prev is None: tr, px = v['close'], v['raw_close']
        else:
            pd_, pseg, pv = prev
            if seg == pseg:
                g = v['close']/pv['close']
                if abs(g-1) > .25: raise SystemExit(f'{sym} {pd_}→{d} 段内单日变动 {g-1:+.1%}，疑似未处理的拆合股')
                tr *= g; px *= v['raw_close']/pv['raw_close']
            else:  # 跨段：用 Robinhood 原始价的同期涨跌（两边都有的相邻交易日）
                key = 'SPY' if sym == 'VOO' and d < '2015' else sym   # 跨段两端用同一标的：A→B 用 SPY，B→C 用 VOO
                r0, r1 = rh[key].get(pd_, {}).get('raw'), rh[key].get(d, {}).get('raw')
                if not r0 or not r1: raise SystemExit(f'{sym} 跨段 {pd_}→{d} 缺 Robinhood 价格')
                g = r1['c']/r0['c']; tr *= g; px *= g; joins.append((pd_, d, round(g-1, 5)))
        series[d] = {'adj': {'o': tr*v['open']/v['close'], 'c': tr}, 'raw': {'o': px*v['open']/v['close'], 'c': px}}
        prev = (d, seg, v)
    out[sym] = series; report[sym] = dict(days=len(series), first=min(series), last=max(series), joins=joins)
(HERE/'data'/'chained-daily.json').write_text(json.dumps(out, separators=(',', ':')))
print(json.dumps(report, ensure_ascii=False))
