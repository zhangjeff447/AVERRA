"""用外置盘已有的 Moomoo 全天分钟线（eight-year-minute-backfill）生成部分 10:00 价格。覆盖不全，仅作初步。"""
import gzip, json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
HERE=Path(__file__).resolve().parent; SRC=HERE.parent/'eight-year-minute-backfill-20261121'; ET=ZoneInfo('America/New_York')
h=json.load(gzip.open(HERE/'data/HISTORY-EXTENDED.json.gz','rt'))
ids=defaultdict(set)
for figi,names in h['aliases'].items():
    for n in names: ids[n].add(figi)
out=defaultdict(dict); stats=defaultdict(int)
for p in sorted(SRC.glob('20??-??-??-*.json')):
    day,sym=p.stem[:10],p.stem[11:]
    r=json.loads(p.read_text())
    if not r.get('valid'): stats['invalid']+=1; continue
    lab={datetime.fromtimestamp(b['time_key']/1000,ET).strftime('%H:%M'):b for b in r['bars']}
    if '09:31' not in lab or '10:01' not in lab: stats['no_0930_or_1000']+=1; continue
    if len(ids[sym])!=1: stats['ambiguous_symbol']+=1; continue
    figi=next(iter(ids[sym])); raw=h['prices'][figi]['raw'].get(day,{}).get('o')
    o0930,o1000=lab['09:31']['open'],lab['10:01']['open']
    split=h['prices'][figi]['split'].get(day,{}).get('o')
    if not any(x and abs(o0930/x-1)<=.005 for x in (raw,split)): stats['open_mismatch']+=1; continue
    out[day][figi]=dict(symbol=sym,o0930=o0930,o1000=o1000,source='moomoo-1min eight-year-minute-backfill'); stats['ok']+=1
(HERE/'data/exec-1000-partial.json').write_text(json.dumps(out,indent=1))
print(dict(stats))
