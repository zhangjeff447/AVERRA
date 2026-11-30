"""Verified report-only installation with external rollback, no service invocation."""
from contextlib import ExitStack
from datetime import datetime,timezone
import fcntl,hashlib,json,os,shutil,sqlite3,sys,tempfile
from pathlib import Path
import preflight
W=Path(__file__).resolve().parent;P=W.parents[1];L=P/'production/etf-duo-reporter';C=W/'candidate'
G=P/'work/etf-strategy-b-v2.1-20261113/research-claude/guardian'
A=Path('<EXTERNAL_DRIVE>/Agent-Rollbacks/anchor-report-1550-20261127')

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
def changes():
 out={}
 for p in C.rglob('*'):
  if not p.is_file() or p.is_symlink() or '__pycache__' in p.parts:continue
  rel=p.relative_to(C)
  if 'state' in rel.parts:continue
  if sha(L/rel)!=sha(p):out[str(rel)]=p
 return out

def replace(path,data,mode=0o644):
 path.parent.mkdir(parents=True,exist_ok=True)
 with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
  t=Path(f.name)
  try:
   os.fchmod(f.fileno(),mode);f.write(data);f.flush();os.fsync(f.fileno());os.replace(t,path)
  finally:t.unlink(missing_ok=True)

def apply(target,files):
 before={};applied=[]
 try:
  for rel,source in files.items():
   dest=target/rel
   assert not dest.is_symlink(),str(dest)
   before[rel]=(dest.read_bytes(),dest.stat().st_mode&0o777) if dest.exists() else None
   replace(dest,source.read_bytes(),before[rel][1] if before[rel] else 0o644);applied.append(rel)
 except BaseException:
  restore(target,before);raise
 return before

def restore(target,before):
 for rel,old in reversed(list(before.items())):
  if old is None:(target/rel).unlink(missing_ok=True)
  else:replace(target/rel,*old)

def main():
 preflight.check()
 result=json.loads((W/'validation-result.json').read_text())
 assert result['adjudication'] is not None and result['model_calls']<=7
 assert result.get('error_code') is None
 files=changes();assert files
 assert all(n.startswith(('research/','tests/')) or n in (
  'service.py','reporting.py','sender.py','plain.py','report_calendar.py','config/service.json',
  'engine/runtime/duo_report_analysis.py','engine/release-manifest.json','package-manifest.json') for n in files)
 with ExitStack() as stack:
  for p in (L/'state/process.lock',G/'guardian.lock'):
   h=stack.enter_context(p.open('rb'));fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
  preflight.check()
  A.mkdir(parents=True,exist_ok=False)
  originals={n:sha(L/n) for n in files}
  for n in files:
   if (L/n).exists():
    target=A/'reporter'/n;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(L/n,target)
    assert sha(target)==originals[n]
  shutil.copy2(G/'guardian.py',A/'guardian.py')
  # Consistent SQLite backup without changing any live rows.
  with sqlite3.connect(f'file:{L}/state/reporting.sqlite?mode=ro',uri=True) as source,sqlite3.connect(A/'reporting.sqlite') as backup:source.backup(backup)
  for n in ('scheduler.stdout.log','scheduler.stderr.log'):
   if (L/'state'/n).exists():shutil.copy2(L/'state'/n,A/n)
  ledger=sha(L/'state/reporting.sqlite');trading=sha(P/'work/quant-anchor-live-20261124/live-release.json')
  reporter_before=guardian_before=None
  try:
   reporter_before=apply(L,files)
   guardian_before=apply(G,{'guardian.py':W/'guardian-candidate/guardian.py'})
   preflight.verify(L)
   assert sha(L/'state/reporting.sqlite')==ledger
   assert sha(P/'work/quant-anchor-live-20261124/live-release.json')==trading
   receipt=dict(status='INSTALLED_AWAITING_NATURAL_1550',installed_at=datetime.now(timezone.utc).isoformat(),
    slots=['15:50'],timezone='America/New_York',report_symbols=['VOO','QQQ','SMH'],
    report_tests=155,guardian_tests=13,saved_data_debate=result['status'],model_calls=result['model_calls'],
    broker_calls=0,telegram_sends=0,ledger_unchanged=True,trading_release_unchanged=True,
    backup=str(A),files={n:dict(before=originals[n],after=sha(L/n)) for n in files},
    guardian_sha256=sha(G/'guardian.py'),package_sha256=sha(L/'package-manifest.json'))
   replace(W/'deployment.json',(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n').encode(),0o600)
  except BaseException:
   if guardian_before is not None:restore(G,guardian_before)
   if reporter_before is not None:restore(L,reporter_before)
   raise
 print(receipt['status'])
if __name__=='__main__':main()
