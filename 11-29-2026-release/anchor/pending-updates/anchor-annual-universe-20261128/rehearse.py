"""Run unmodified installer logic against copied files and a fake launchctl only."""
import ast
from datetime import datetime,timezone,timedelta
from hashlib import sha256
import json,os
from pathlib import Path
from shutil import copy2,copytree
import subprocess
from tempfile import TemporaryDirectory

PROJECT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
PACKAGES=('anchor-core-dca-1555-20261128','anchor-quant-ma200-ban-20261128','anchor-annual-universe-20261128')
LIVE=PROJECT/'work/quant-anchor-live-20261124'

class Clock(datetime):
    @classmethod
    def now(cls,tz=None): return datetime.now(tz)+timedelta(days=3)

def digest(p):return sha256(p.read_bytes()).hexdigest()

def run(root, package, fail=False):
    here=root/'work'/package;project=root
    live=root/'work/quant-anchor-live-20261124'
    guardian=root/'guardian';profiles=guardian/'profiles.json'
    manifest=live/'live-release.json';state=root/'state/quant-anchor-live'
    health=root/'health.json'
    config=json.loads(profiles.read_text());standby=guardian/'standby'/config['com.averra.quant.first']['snapshot']
    replacements={'project':project,'live':live,'state':state,'guardian':guardian,'profiles':profiles,
      'plist':root/'fake.plist','paused':guardian/'paused/com.averra.quant.first',
      'manifest':manifest,'marker':state/'enabled','backup':root/'backups'/(package+('-fail' if fail else ''))}
    tree=ast.parse((here/'install.py').read_text())
    # Root and OS effects are replaced; all release, backup and rollback checks execute.
    nodes=[]
    for node in tree.body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            name=node.targets[0].id
            if name in replacements:
                node.value=ast.Call(func=ast.Name(id='Path',ctx=ast.Load()),args=[ast.Constant(str(replacements[name]))],keywords=[])
        if isinstance(node,ast.FunctionDef) and node.name=='launch':continue
        nodes.append(node)
    tree.body=nodes;ast.fix_missing_locations(tree)
    kicks=[]
    def fake_launch(*args,**kw):
        assert args[0] in ('print','kickstart')
        if args[0]=='kickstart':
            kicks.append(args)
            if fail and len(kicks)==1:raise RuntimeError('injected_restart_failure')
            health.write_text(json.dumps({'status':'MARKET_CLOSED','checked_at':Clock.now(timezone.utc).isoformat()}))
        return subprocess.CompletedProcess(args,0,stdout=f'state = running\n{live}/live_service.py',stderr='')
    # datetime import is replaced after imports, before the installer reads the clock.
    at=next(i for i,n in enumerate(tree.body) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='now' for t in n.targets))
    tree.body.insert(at,ast.Assign(targets=[ast.Name(id='datetime',ctx=ast.Store())],value=ast.Name(id='Clock',ctx=ast.Load())))
    ast.fix_missing_locations(tree)
    before={str(p):digest(p) for p in [live/'core_schedule.py',live/'quant_plan.py',live/'anchor_cycle.py',live/'daily_inputs.py',manifest,state/'enabled',profiles,*standby.glob('*.py'),standby/'live-release.json']}
    ledger={p.name:digest(p) for p in state.glob('*') if p.is_file() and p.name!='enabled'}
    env={'__file__':str(here/'install.py'),'__name__':'__sandbox__','launch':fake_launch,'Clock':Clock}
    try:exec(compile(tree,str(here/'install.py'),'exec'),env)
    except RuntimeError as exc:
        assert fail and str(exc)=='injected_restart_failure'
        assert all(digest(Path(p))==h for p,h in before.items()),'rollback mismatch'
    else:
        assert not fail
        assert json.loads((here/'deployment.json').read_text())['runtime_status']=='MARKET_CLOSED'
    assert ledger=={p.name:digest(p) for p in state.glob('*') if p.is_file() and p.name!='enabled'}
    assert not replacements['paused'].exists()
    return {'package':package,'mode':'rollback' if fail else 'install','status':'PASS','ledger_unchanged':True,'launchctl_calls':'fake only'}

results=[]
with TemporaryDirectory(dir=HERE.parent,prefix='sandbox-') as temp:
    root=Path(temp)
    (root/'backups').mkdir()
    for p in PACKAGES:copytree(PROJECT/'work'/p,root/'work'/p)
    (root/'work/anchor-annual-universe-20261128/dryrun-code.json').write_text(json.dumps({'matches_live_november':True,'simulation_only':True}))
    manifest=json.loads((LIVE/'live-release.json').read_text())
    for name in manifest['code']:
        dst=root/name;dst.parent.mkdir(parents=True,exist_ok=True);copy2(PROJECT/name,dst)
    live=root/'work/quant-anchor-live-20261124'
    manifest['health_path']=str(root/'health.json')
    (live/'live-release.json').write_text(json.dumps(manifest))
    state=root/'state/quant-anchor-live';state.mkdir(parents=True)
    (state/'enabled').write_text(manifest['release_id'])
    for n in ('risk.sqlite','opening.sqlite','journal.sqlite','cycles.jsonl','session-frame.json'):copy2(PROJECT/'state/quant-anchor-live'/n,state/n)
    guardian=root/'guardian';standby=guardian/'standby/sandbox';standby.mkdir(parents=True);(guardian/'paused').mkdir()
    for n in ('core_schedule.py','quant_plan.py','anchor_cycle.py','live-release.json'):copy2(live/n,standby/n)
    (guardian/'profiles.json').write_text(json.dumps({'com.averra.quant.first':{'root':str(live),'snapshot':'sandbox','code':{n:digest(standby/n) for n in ('core_schedule.py','quant_plan.py','anchor_cycle.py','live-release.json')}}}))
    (root/'health.json').write_text(json.dumps({'status':'MARKET_CLOSED','checked_at':Clock.now(timezone.utc).isoformat()}))
    for p in PACKAGES:
        results.append(run(root,p,True))
        results.append(run(root,p,False))
(HERE/'sandbox.json').write_text(json.dumps(results,indent=2));print(json.dumps(results,indent=2))
