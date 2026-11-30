"""Move Anchor's two weekly core buys to 5 minutes before the prior session's close, while the market is closed."""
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
backup=Path('<EXTERNAL_DRIVE>/Agent-Rollbacks/anchor-core-dca-1555-20261128')
names=('core_schedule.py',)
# Live files this candidate was built from (release 7a6e33b7…, after the 10:00–16:00 window install).
base={'core_schedule.py': 'c022d1ff3562f7bb3d6db919dc405c078ce92fca4a52fb77ec41a1d191ab37ea',
      'quant_plan.py': 'b8817a2677ea8467e596dca8af7e4a43fac5ec472ca39e9e50700ce048d5bbc1',
      'native_order.py': 'f93b99a97fbc77cc269538c81730ba3e593d44873ca5878f50243d2db1684d1f',
      'trade_window.py': '7ca7dac1590026b46386a4c51fc1bf58c36018c365c773361e45c88c374c88cc',
      'live_service.py': 'd8dd65530f3f6583ad20f0cfb0703e10e4200a73b06881b99954e88aa06cb5ff',
      'anchor_broker.py': '28ed5c4c3ef76f25e60e8be0ac3397c2719cd933680aada0fbf95287b1708898'}
# 周一 11/30 的第一笔仍按旧代码 11:00 买；收盘后再装，周四 12/3 15:55 买该周第二笔，不留空档。
EARLIEST=datetime.fromisoformat('2026-11-30T16:00:00-05:00')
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
assert re.search(r'\b211 passed\b',(here/'tests.log').read_text())
for name,key in base.items():
    assert digest(live/name)==key,'live_changed_since_candidate:'+name
assert '(now.hour, now.minute) == (11, 0)' in (live/'core_schedule.py').read_text()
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
sources={name:(here/'candidate'/name).read_bytes() for name in names}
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
    handle.write('Anchor core DCA 15:55 install\n')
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
receipt=dict(status='LIVE_CORE_DCA_1555_INSTALLED',at=armed.astimezone(ET).isoformat(),
             release_id=new_launch['release_id'],backup=str(backup),tests='211 passed',
             runtime_status=health['status'])
(here/'deployment.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt,indent=2))
