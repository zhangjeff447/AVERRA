from datetime import datetime
import json
from zoneinfo import ZoneInfo

ET=ZoneInfo('America/New_York')


def delayed_ratio(folder, day, symbol, split_open, raw_open):
    path=folder/f'{day}-{symbol}.json'
    if not path.is_file():
        return None
    row=json.loads(path.read_text())
    bars=row.get('bars',[])
    if not row.get('valid') or len(bars)<2:
        return None
    t=[datetime.fromtimestamp(b['time_key']/1000,ET).strftime('%Y-%m-%d %H:%M') for b in bars[:2]]
    first,second=(b['open'] for b in bars[:2])
    if t!=[f'{day} 09:31',f'{day} 09:32'] or min(first,second)<=0:
        return None
    if not any(x and abs(first/x-1)<=.005 for x in (split_open,raw_open)):
        return None
    return second/first
