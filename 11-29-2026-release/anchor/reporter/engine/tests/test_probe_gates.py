import ast,importlib.util,json,sys
from datetime import datetime
import pytest
from common import ROOT

@pytest.fixture
def probe(tmp_path,monkeypatch):
    import read_only_probe as p
    now=datetime.fromisoformat('2026-10-20T14:05:04+00:00')
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return now if tz is None else now.astimezone(tz)
    monkeypatch.setattr(p,'ROOT',tmp_path);monkeypatch.setattr(p,'datetime',Clock)
    monkeypatch.setattr(p.resource,'setrlimit',lambda *args:None)
    monkeypatch.setattr(p.signal,'signal',lambda *args:None);monkeypatch.setattr(p.signal,'alarm',lambda *args:None)
    monkeypatch.setattr(p,'verify',lambda:True);monkeypatch.setattr(p,'sha',lambda *args:'fixture-release')
    monkeypatch.setattr(p,'read',lambda *args:dict(status='FAIL',release_hash='fixture-release',evidence_sha256={}))
    monkeypatch.setattr(p.quotes,'keys',lambda:pytest.fail('gate must run before credential access'))
    return p,tmp_path

def test_readiness_failure_does_not_load_credentials_or_network(probe,monkeypatch,capsys):
    p,root=probe;monkeypatch.setattr(sys,'argv',['probe','--day','2026-10-20','--slot','10:05']);p.main()
    result=json.loads(capsys.readouterr().out)
    assert result['status']=='FAIL' and result['reason']=='offline_or_safety_gate_missing'
    assert not (root/'state/read-only-acceptance/2026-10-20-10-05/network-only').exists()

def test_duplicate_probe_does_not_rewrite_result_or_access_key(probe,monkeypatch,capsys):
    p,root=probe;monkeypatch.setattr(sys,'argv',['probe','--day','2026-10-20','--slot','10:05']);p.main();capsys.readouterr()
    path=root/'state/read-only-acceptance/2026-10-20-10-05/result.json';before=path.read_bytes();p.main()
    assert json.loads(capsys.readouterr().out)['status']=='ALREADY_CLAIMED_NO_REPLAY' and path.read_bytes()==before

def test_missed_probe_never_backfills_or_reads_key(probe,monkeypatch,capsys):
    p,_=probe;monkeypatch.setattr(sys,'argv',['probe','--day','2026-10-19','--slot','10:05']);p.main()
    assert json.loads(capsys.readouterr().out)['status']=='MISSED'

def test_installer_hard_denies_even_when_fake_phase_gate_passes(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('v321_installer',ROOT/'install.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    monkeypatch.setattr(m,'verify',lambda:True);monkeypatch.setattr(m,'sha',lambda *args:'fixture-release')
    monkeypatch.setattr(m,'read',lambda *args:dict(status='PASS',deploy_allowed=True,release_hash='fixture-release'))
    monkeypatch.setattr(m.subprocess,'run',lambda *args,**kwargs:pytest.fail('no launchctl in development'))
    with pytest.raises(PermissionError,match='development_only'):m.install()

def test_parent_validator_and_strategy_protocol_are_unchanged():
    old=ROOT.with_name('etf-dual-shadow-v3.2-candidate')
    def function(path,name):
        source=path.read_text();node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==name)
        return ast.dump(node,include_attributes=False)
    assert function(old/'runtime/quotes.py','validate')==function(ROOT/'runtime/quotes.py','validate')
    a=json.loads((old/'protocol.json').read_text());b=json.loads((ROOT/'protocol.json').read_text())
    b.pop('quote_acquisition');a.pop('version');b.pop('version');assert a==b
