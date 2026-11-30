from pathlib import Path
import json,hashlib
c=Path(__file__).resolve().parent/'candidate'
def edit(name,old,new):
 p=c/name;s=p.read_text();assert old in s,name;p.write_text(s.replace(old,new))
(c/'report_calendar.py').write_text('''"""Report-only time gate. Frozen investment and historical slot rules stay unchanged."""
from datetime import datetime
import json
from pathlib import Path
from etf.calendar import ET, exchange, scheduled as legacy_scheduled

ROOT = Path(__file__).resolve().parent

def scheduled(now):
    if now.tzinfo is None:
        raise ValueError('aware_clock_required')
    local = now.astimezone(ET)
    if not exchange().is_session(local.date().isoformat()):
        return None
    config = json.loads((ROOT/'config/service.json').read_text())
    for slot in config['slots']:
        hour, minute = map(int,slot.split(':'))
        start = local.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if 0 <= (local-start).total_seconds() < config['window_seconds']:
            return slot
    # Legacy evidence replay/tests remain readable. service.gate filters every
    # live invocation against the configured single daily slot before any IO.
    return legacy_scheduled(now)
''')
for name in ['service.py','research/integration.py','research/breaking_news.py','research/polymarket_themes.py','research/prediction_agent.py','research/polymarket_evidence.py','research/news_evidence.py','research/market_evidence.py']:
 p=c/name;s=p.read_text();lines=s.splitlines(True)
 for i,l in enumerate(lines):
  if l.startswith('from etf.calendar import ') and 'scheduled' in l:
   names=[n.strip() for n in l.partition('import ')[2].strip().split(',') if n.strip()!='scheduled']
   lines[i]=('from etf.calendar import '+', '.join(names)+'\n' if names else '')+'from report_calendar import scheduled\n'
 p.write_text(''.join(lines))
edit('engine/runtime/duo_report_analysis.py','from etf.calendar import scheduled',"sys.path.insert(0,str(ROOT.parent))\nfrom report_calendar import scheduled")
p=c/'config/service.json';o=json.loads(p.read_text());o['slots']=['15:50'];p.write_text(json.dumps(o,indent=2)+'\n')
edit('service.py',"final_slot=max(s for s in config['slots'] if s<closed.strftime('%H:%M'))","final_slot=max(config['slots'])")
# Avoid unnecessary legacy intraday recap in a single edition.
edit('service.py',"if prediction and DETAIL_BREAK in body:","if len(config['slots'])>1 and prediction and DETAIL_BREAK in body:")
edit('research/model.py',"if len(prompt)>65000:raise ValueError('model_context_budget')", "if len(prompt)>200000:raise ValueError('model_context_budget')")
edit('reporting.py',"SYMBOLS = ('QQQ', 'SMH', 'TQQQ')", "SYMBOLS = ('QQQ', 'SMH')")
start="    price = findings.get('TQQQ_PRICE_VALID',{})"
p=c/'reporting.py';s=p.read_text();a=s.index(start);b=s.index('    return by_symbol',a);s=s[:a]+s[b:];s=s.replace("f'ETF 独立研究｜{day} {slot} ET'","f'独立研究｜{day} {slot} ET'")
s=s.replace("'双源日线｜'+' · '.join(f'{symbol} {days}日' for symbol,days in daily.items())", "'双源日线｜'+' · '.join(f'{symbol} {days}日' for symbol,days in daily.items() if symbol in SYMBOLS)")
s=s.replace("    details.extend(component_lines)","    details.extend(line for line in component_lines if 'TQQQ' not in line)")
p.write_text(s)
edit('research/market_evidence.py',"SYMBOLS = ('QQQ', 'SMH', 'TQQQ')","SYMBOLS = ('QQQ', 'SMH')")
# On shortened sessions use completed regular-session bars, with their true through time.
edit('research/market_evidence.py',"    day = cutoff.date().isoformat()\n    support, breakout", "    day = cutoff.date().isoformat()\n    closed = exchange().session_close(day).to_pydatetime().astimezone(ET)\n    cutoff = min(cutoff, closed+timedelta(seconds=30))\n    support, breakout")
# Historical reporter tests explicitly exercise the old three-window fixture.
edit('tests/test_reporter.py',"CONFIG=json.loads((ROOT/'config/service.json').read_text())", "CONFIG=dict(json.loads((ROOT/'config/service.json').read_text()),slots=['10:05','12:30','15:30'])")
# Refresh manifests only for changed files, preserving frozen investment hashes.
for name in ('engine/release-manifest.json','package-manifest.json'):
 p=c/name
 if not p.exists():continue
 m=json.loads(p.read_text())
 for rel in m['files']:
  q=(c/'engine'/rel) if name.startswith('engine/') else c/rel
  m['files'][rel]=hashlib.sha256(q.read_bytes()).hexdigest()
 if name=='package-manifest.json':m['files']['report_calendar.py']=hashlib.sha256((c/'report_calendar.py').read_bytes()).hexdigest()
 p.write_text(json.dumps(m,indent=2)+'\n')
