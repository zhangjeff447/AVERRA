"""把 Alpaca 30 分钟 K 线整理为 replay 用的 {day:{figi:{o0930,o1000}}}，并用冻结历史的原始开盘价校验身份。"""
import gzip, json
from collections import Counter
from pathlib import Path
HERE = Path(__file__).resolve().parent
h = json.load(gzip.open(HERE/'data'/'HISTORY-EXTENDED.json.gz', 'rt'))
out, stats = {}, Counter()
for p in sorted((HERE/'data'/'alpaca-30min').glob('*.json')):
    r = json.loads(p.read_text()); figi = r['figi']
    for day, v in r['days'].items():
        if 'o0930' not in v or 'o1000' not in v: stats['incomplete_bar'] += 1; continue
        raw = h['prices'][figi]['raw'].get(day, {}).get('o')
        if raw is None: stats['no_history_day'] += 1; continue
        if abs(v['o0930']/raw - 1) > .005: stats['open_mismatch_gt_50bp'] += 1; continue
        out.setdefault(day, {})[figi] = dict(symbol=v.get('symbol'), o0930=v['o0930'], o1000=v['o1000'], source='alpaca-sip-30min-raw')
        stats['ok'] += 1
(HERE/'data'/'exec-1000.json').write_text(json.dumps(out, separators=(',', ':')))
print(dict(stats))
