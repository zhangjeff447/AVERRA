"""Reversible installation against temporary copies, never production."""
from pathlib import Path
import json,shutil,tempfile
import install
with tempfile.TemporaryDirectory() as t:
 target=Path(t)/'reporter';target.mkdir()
 files=install.changes()
 for n in files:
  if (install.L/n).exists():
   (target/n).parent.mkdir(parents=True,exist_ok=True);shutil.copy2(install.L/n,target/n)
 before={n:install.sha(target/n) for n in files}
 old=install.apply(target,files)
 assert all(install.sha(target/n)==install.sha(s) for n,s in files.items())
 install.restore(target,old)
 assert {n:install.sha(target/n) for n in files}==before
 guardian=Path(t)/'guardian';guardian.mkdir();shutil.copy2(install.G/'guardian.py',guardian/'guardian.py')
 before=install.sha(guardian/'guardian.py')
 old=install.apply(guardian,{'guardian.py':install.W/'guardian-candidate/guardian.py'})
 assert install.sha(guardian/'guardian.py')!=before
 install.restore(guardian,old);assert install.sha(guardian/'guardian.py')==before
(install.W/'sandbox.json').write_text(json.dumps(dict(install='PASS',rollback='PASS',report_files=len(files),guardian_files=1,broker_calls=0,telegram_sends=0),indent=2)+'\n')
print('PASS: reporter + guardian installation and exact rollback')
