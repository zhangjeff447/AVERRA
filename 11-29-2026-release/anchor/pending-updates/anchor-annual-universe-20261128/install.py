"""Annual roster by year (+IPO/merger tolerance), FRED fallback for VIX/VXN, readable error codes.
--stage code: now (after the 1555 and MA200 candidates).  --stage roster --year 2027: after build_roster/add_roster, 2027-01-01..03."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from shutil import copy2
import subprocess
import sys
import tempfile
from time import monotonic, sleep

import exchange_calendars

here=Path(__file__).resolve().parent
project=here.parents[1]
live=here.parent/'quant-anchor-live-20261124'
state=project/'state/quant-anchor-live'
guardian=Path.home()/'Applications/AverraResilience'
profiles=guardian/'profiles.json'
label='com.averra.quant.first'
plist=Path.home()/'Library/LaunchAgents'/f'{label}.plist'
domain=f'gui/{os.getuid()}'
job=f'{domain}/{label}'
paused=guardian/'paused'/label
manifest=live/'live-release.json'
marker=state/'enabled'
_ap=argparse.ArgumentParser();_ap.add_argument('--stage',choices=('code','roster'),default='code');_ap.add_argument('--year')
_args=_ap.parse_args();STAGE=_args.stage;YEAR=_args.year
if STAGE=='roster' and not YEAR: raise SystemExit('--year required')
backup=Path('<EXTERNAL_DRIVE>/Agent-Rollbacks/anchor-annual-universe-20261128'+('' if STAGE=='code' else f'-roster-{YEAR}'))
names=('daily_inputs.py','anchor_cycle.py') if STAGE=='code' else ('daily_inputs.py',f'frozen-{YEAR}-roster.json')
source_dir=here/'candidate' if STAGE=='code' else here/f'roster-{YEAR}'/'candidate'
# Live files this candidate was built from: 1555 core + MA200-ban candidates installed on top of release 7a6e33b7…
base={'core_schedule.py': '36e6571e38e56313038951552336c7944ba4f79eecd61ee36593b687c76ed5d1',
      'anchor_cycle.py': '5372ae57077b9fae2789100d4ede217d8d9ee5ef8fda98a88b57547471276f16',
      'quant_plan.py': '79705b3b8bb9aafc87ad4ff5e92d7377c4491a094112dd40b8e46340b2298d39',
      'frozen_selection.py': '33acafd80003fc6b05498acc39bdd4102e5ec8f4c8f4141b6dfadc59648acb9b',
      'frozen-2026-roster.json': 'cf2f61b6416872e4ab46d0522486ad931be01460d54c51164b711cd9867b1a72',
      'native_order.py': 'f93b99a97fbc77cc269538c81730ba3e593d44873ca5878f50243d2db1684d1f',
      'trade_window.py': '7ca7dac1590026b46386a4c51fc1bf58c36018c365c773361e45c88c374c88cc',
      'live_service.py': 'd8dd65530f3f6583ad20f0cfb0703e10e4200a73b06881b99954e88aa06cb5ff',
      'anchor_broker.py': '28ed5c4c3ef76f25e60e8be0ac3397c2719cd933680aada0fbf95287b1708898'}
if STAGE=='code':
    base['daily_inputs.py']='39d46fd5a8490210589f00ae5600f7e0939507a2ed8292e9d41aba89c5627968'
else:
    # 年末时实盘应已依次装好：本候选第一步、每日备份、只读近 120 天订单、恐慌指数故障按恐慌处理（2026-11-29 更新）。
    base['daily_inputs.py']='e4856ddd225ee4e95c8c8b475e189f8849726e7807562dbf32dfb1ef6d0ab2fc'
    base['anchor_cycle.py']='b613ced3e4b41f22d0f77c2731625f03e6d706a17ca3ba086f54263d61501dfa'
    base['live_service.py']='cdbc489ed31896e779809fa1ff9d7abd3e2b1d4a73a77cea5bfc5e22c5edd41a'
    base['anchor_broker.py']='c616f57c92ad68db9fdbc8ee1b63ee5c3e236b33ff75b611f651688ddc5e3788'
    base['state_backup.py']='be4d1b3852e89d056c4e05fe2103271c4f6aa850bdfaaac36a7ae80433592731'
    base['native_notifications.py']='571577743ecb9dfcdd5df14dcc5d2d07364e08ee0f394d17b3c5e5cf4fe76f40'
EARLIEST=datetime.fromisoformat('2026-11-30T16:00:00-05:00' if STAGE=='code' else '2026-12-31T16:00:00-05:00')
sys.path.insert(0,str(project/'production/etf-return-first/agent'))
sys.path.insert(0,str(live))
from paper_forward import ET

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

def replace(path,data,mode):
    fd,temp=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            os.fchmod(stream.fileno(),mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)

def launch(*args, check=True):
    return subprocess.run(['launchctl',*args],check=check,capture_output=True,text=True,timeout=15)

def verify_release(value):
    for name,key in value['code'].items():
        assert digest(project/name)==key,name
    assert marker.read_text().strip()==value['release_id']

now=datetime.now(ET)
calendar=exchange_calendars.get_calendar('XNYS')
day=now.date().isoformat()
assert now>=EARLIEST, 'install_after_monday_2026_11_30_close'
assert not calendar.is_session(day) or now > calendar.session_close(day), 'market_not_closed'
assert re.search(r'\b227 passed\b',(here/('tests.log' if STAGE=='code' else f'tests-roster-{YEAR}.log')).read_text())
for name,key in base.items():
    assert digest(live/name)==key,'live_changed_since_candidate:'+name
if STAGE=='code':
    assert 'ROSTER_SHAS' not in (live/'daily_inputs.py').read_text()
    assert json.loads((here/'dryrun-code.json').read_text())['matches_live_november'] is True
else:
    assert not (live/f'frozen-{YEAR}-roster.json').exists()
    assert json.loads((here/f'dryrun-roster-{YEAR}.json').read_text())['year']==YEAR
assert not paused.exists()
old_launch=json.loads(manifest.read_text())
verify_release(old_launch)
details=launch('print',job).stdout
assert str(live/'live_service.py') in details and 'state = running' in details
config=json.loads(profiles.read_text())
profile=config[label]
assert Path(profile['root'])==live
standby=guardian/'standby'/profile['snapshot']
new_launch=json.loads(manifest.read_text())
sources={name:(source_dir/name).read_bytes() for name in names}
for name,data in sources.items():
    path=live/name
    new_launch['code'][str(path.relative_to(project))]=sha256(data).hexdigest()
new_launch['release_id']=sha256(json.dumps(new_launch['code'],sort_keys=True).encode()).hexdigest()
sources[manifest.name]=json.dumps(new_launch,indent=2).encode()
for name,data in sources.items():
    profile['code'][name]=sha256(data).hexdigest()

plan={**{live/n:(data,0o644) for n,data in sources.items()},
      **{standby/n:(data,0o644) for n,data in sources.items()},
      profiles:(json.dumps(config,indent=2,ensure_ascii=False).encode(),0o600),
      marker:(new_launch['release_id'].encode(),0o600)}
old={}
backup.mkdir(mode=0o700)
for index,path in enumerate(plan):
    if path.exists():
        assert not path.is_symlink()
        dst=backup/f'{index:02d}-{path.name}'
        copy2(path,dst)
        assert digest(path)==digest(dst)
        old[path]=dst
    else:
        old[path]=None
(backup/'paths.json').write_text(json.dumps({str(p):b.name if b else None for p,b in old.items()},indent=2))
for name in ('risk.sqlite', 'opening.sqlite', 'journal.sqlite', 'cycles.jsonl', 'session-frame.json'):
    source=state/name
    target=backup/name
    copy2(source,target)
    assert digest(source)==digest(target), name
touched=False
with paused.open('x') as handle:
    handle.write('Anchor annual universe install '+STAGE+'\n')
try:
    touched=True
    for path,(data,mode) in plan.items():
        replace(path,data,mode)
        assert path.read_bytes()==data
    verify_release(new_launch)
    armed=datetime.now(timezone.utc)
    launch('kickstart','-k',job)
    health_path=Path(new_launch['health_path'])
    deadline=monotonic()+22
    while monotonic()<deadline:
        state_text=launch('print',job).stdout
        health=json.loads(health_path.read_text())
        if ('state = running' in state_text and health.get('status')=='MARKET_CLOSED'
                and datetime.fromisoformat(health['checked_at'])>=armed):
            verify_release(new_launch)
            break
        sleep(1)
    else:
        raise ValueError('restarted_service_health_unverified')
except BaseException:
    if touched:
        for path,dst in old.items():
            if dst is None:
                path.unlink(missing_ok=True)
            else:
                replace(path,dst.read_bytes(),dst.stat().st_mode&0o777)
        verify_release(old_launch)
        launch('kickstart','-k',job)
    raise
finally:
    paused.unlink(missing_ok=True)
receipt=dict(status='LIVE_ANNUAL_UNIVERSE_CODE_INSTALLED' if STAGE=='code' else f'LIVE_ROSTER_{YEAR}_INSTALLED',at=armed.astimezone(ET).isoformat(),
             release_id=new_launch['release_id'],backup=str(backup),tests='227 passed',
             runtime_status=health['status'])
(here/('deployment.json' if STAGE=='code' else f'deployment-roster-{YEAR}.json')).write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt,indent=2))
