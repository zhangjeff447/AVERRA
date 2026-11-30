"""Send today's sealed community capture once to the existing Telegram destination."""
from datetime import datetime,timezone,timedelta
import json,sqlite3,sys
from pathlib import Path
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.discord_agent import collect
from sender import send
NY=ZoneInfo('America/New_York')

def run(root=ROOT,now=None,sender=None):
    now=now or datetime.now(timezone.utc)
    _,view=collect(root,now)
    if view.get('status')!='READY':return {'status':'NO_FRESH_CAPTURE'}
    day=now.astimezone(NY).date().isoformat()
    names={'暴富QQQ':'Q姐','给瘸子代言的叔':'大叔'}
    lines=['社区观点摘要｜'+day]
    for item in view['items']:
        lines.append(names.get(item['speaker'],item['speaker'])+' · '+item['symbol']+'：'+item['opinion'])
    if not view['items']:lines.append('前一日没有投资相关观点。')
    lines.append('原帖发布：'+view['posted_at']+'；报告日：'+view['report_day'])
    text='\n\n'.join(lines)
    if len(text)>4000:raise ValueError('summary_exceeds_telegram_limit')
    db=sqlite3.connect(Path(root)/'state/discord-e/morning-delivery.sqlite')
    db.execute('CREATE TABLE IF NOT EXISTS deliveries(day TEXT PRIMARY KEY,status TEXT NOT NULL,body TEXT NOT NULL,receipt TEXT)')
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM deliveries WHERE day=?',(day,)).fetchone():return {'status':'ALREADY_ATTEMPTED'}
        db.execute('INSERT INTO deliveries VALUES (?,?,?,NULL)',(day,'SENDING',text))
    try:r=(sender or (lambda t:send(Path(root)/'config/telegram.json',t)))(text)
    except Exception:r={'status':'UNKNOWN'}
    with db:db.execute('UPDATE deliveries SET status=?,receipt=? WHERE day=?',(r['status'],json.dumps(r),day))
    return r

if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False))
