"""R21：把 5 分钟线整理成"每只股票每天各时点价格"。可续跑（已做过且源未变的跳过）。只读。
用法：python3 intraday_summary.py <5分钟线根目录> <输出目录>"""
import sys, os, glob, gzip, csv
from datetime import datetime
from zoneinfo import ZoneInfo
ET = ZoneInfo('America/New_York')
SRC, OUT = sys.argv[1], sys.argv[2]; os.makedirs(OUT, exist_ok=True)
TIMES = ['09:30', '09:35', '09:40', '09:45', '10:00', '10:30', '11:00', '12:00', '14:00', '15:30', '15:55']
for sdir in sorted(glob.glob(os.path.join(SRC, '*'))):
    sym = os.path.basename(sdir); out = os.path.join(OUT, f'{sym}.csv')
    files = sorted(glob.glob(os.path.join(sdir, '*.csv.gz')))
    if not files: continue
    if os.path.exists(out) and os.path.getmtime(out) > max(os.path.getmtime(f) for f in files): continue
    days = {}
    for f in files:
        for r in csv.DictReader(gzip.open(f, 'rt')):
            t = datetime.fromisoformat(r['t'].replace('Z', '+00:00')).astimezone(ET)
            d = days.setdefault(t.strftime('%Y-%m-%d'), {})
            hm = t.strftime('%H:%M'); d[hm] = (float(r['o']), float(r['c']), float(r['v'] or 0))
    with open(out + '.tmp', 'w', newline='') as fh:
        w = csv.writer(fh); w.writerow(['day'] + [f'p{x.replace(":", "")}' for x in TIMES] + ['close', 'v0930', 'bars'])
        for day in sorted(days):
            d = days[day]; last = max(d)
            row = [day] + [d[x][0] if x in d else '' for x in TIMES] + [d[last][1], d['09:30'][2] if '09:30' in d else '', len(d)]
            w.writerow(row)
    os.replace(out + '.tmp', out); print(sym, len(days), flush=True)
