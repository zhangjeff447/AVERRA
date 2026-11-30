"""把 5 分钟 K 线整理为指定执行时点的价格文件 data/exec-<HHMM>.json：{day:{figi:{o0930,o_exec}}}。
用冻结历史的原始开盘价校验身份（09:30 价偏差 >0.5% 剔除），与 build_full_prices.py 相同。"""
import gzip, json, sys
from collections import Counter
from pathlib import Path
HERE = Path(__file__).resolve().parent
at = sys.argv[1]  # 例如 0935、0945、1000
key = 'o' + at
h = json.load(gzip.open(HERE/'data'/'HISTORY-EXTENDED.json.gz', 'rt'))
out, stats = {}, Counter()
for p in sorted((HERE/'data'/'alpaca-5min').glob('*.json')):
    r = json.loads(p.read_text()); figi = r['figi']
    for day, v in r['days'].items():
        if 'o0930' not in v or key not in v: stats['incomplete_bar'] += 1; continue
        raw = h['prices'][figi]['raw'].get(day, {}).get('o')
        if raw is None: stats['no_history_day'] += 1; continue
        if abs(v['o0930']/raw - 1) > .005: stats['open_mismatch_gt_50bp'] += 1; continue
        out.setdefault(day, {})[figi] = dict(symbol=v.get('symbol'), o0930=v['o0930'], o_exec=v[key], source='alpaca-sip-5min-raw')
        stats['ok'] += 1
(HERE/'data'/f'exec-{at}.json').write_text(json.dumps(out, separators=(',', ':')))
print(at, dict(stats))
