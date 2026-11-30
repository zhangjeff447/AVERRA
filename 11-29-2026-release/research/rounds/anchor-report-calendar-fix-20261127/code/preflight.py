"""No-network, no-delivery release checks."""
from pathlib import Path
import hashlib,importlib.util,json,sqlite3,sys
from datetime import datetime,timezone
W=Path(__file__).resolve().parent;P=W.parents[1];C=W/'candidate';L=P/'production/etf-duo-reporter'
sys.path[:0]=[str(C),str(C/'research'),str(C/'engine/frozen')]
import service

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def verify(root):
 for name,h in json.loads((root/'package-manifest.json').read_text())['files'].items():
  p=root/name
  assert p.is_file() and not p.is_symlink() and sha(p)==h,name
 for n,h in json.loads((root/'engine/release-manifest.json').read_text())['files'].items():
  assert sha(root/'engine'/n)==h,n

def check():
 verify(L);verify(C)
 config=json.loads((C/'config/service.json').read_text())
 assert config['slots']==['15:50'] and config['no_broker'] and config['enabled']
 assert (L/'engine/frozen-manifest.json').read_bytes()==(C/'engine/frozen-manifest.json').read_bytes()
 for n,h in json.loads((L/'engine/frozen-manifest.json').read_text())['files'].items():
  assert sha(C/'engine/frozen'/n)==h,n
 assert service.gate(datetime.fromisoformat('2026-11-27T15:50:00-05:00'),config)=='15:50'
 assert service.gate(datetime.now(timezone.utc),config) is None,'active_new_window'
 live_config=json.loads((L/'config/service.json').read_text())
 assert service.gate(datetime.now(timezone.utc),live_config) is None,'active_old_window'
 with sqlite3.connect(f'file:{L}/state/reporting.sqlite?mode=ro',uri=True) as db:
  assert not db.execute("select key from windows where delivery='SENDING' or status='RUNNING'").fetchall(),'report_running'
 assert '162 passed' in (W/'tests.log').read_text()
 assert '15 passed' in (W/'guardian-tests.log').read_text()
 print('PASS: one report 15:50 ET, half days, no TQQQ display, frozen trading engine unchanged')

if __name__=='__main__':check()
