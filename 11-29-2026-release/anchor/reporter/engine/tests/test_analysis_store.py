import json,subprocess,sys,sqlite3,copy
from pathlib import Path
import pytest
from helpers import market,b_input,DAY,SEAL,pair
from common import ROOT,verify,digest
from intraday_analysis import inputs,seal_pair
from intraday_store import connect,append,recorded,checkpoint,latest

def test_prior_daily_only_and_frozen_bytes():
    assert verify();a,b=inputs(market(),b_input(),DAY);assert a['date']=='2026-10-19' and b['date']==a['date'] and b['cutoff']==SEAL
    m=market();m['bars']['QQQ'][-1]['date']=DAY
    with pytest.raises(ValueError,match='partial_or_future'):inputs(m,b_input(),DAY)

def test_both_independent_workers_complete_before_fusion(tmp_path):
    m=market();a,b=inputs(m,b_input(),DAY)
    p=seal_pair(a,b,tmp_path,DAY+':10:05',observed_cutoff=SEAL,current_signal=m['current_signal'])
    assert p['decision']['mode']=='BUY_NORMAL' and p['decision']['b_status']=='NEEDS_DATA'
    assert p['a_hash']==digest(p['a']) and p['b_hash']==digest(p['b'])
    p2=seal_pair(a,b,tmp_path,DAY+':12:30',observed_cutoff=SEAL,current_signal=m['current_signal'],previous=p['decision'])
    assert len(list((tmp_path/'analysts').glob('*/A/memory.sqlite')))==2
    assert len(list((tmp_path/'analysts').glob('*/B/memory.sqlite')))==2
    assert p2['slot_key']!=p['slot_key'] and p2['signal_reference_session']=='2026-10-19'

def test_no_fusion_when_b_process_fails(tmp_path,monkeypatch):
    import feeds
    original=feeds.analyze_role
    def analyze(role,*args):
        if role=='B':raise RuntimeError('B_failed')
        return original(role,*args)
    monkeypatch.setattr(feeds,'analyze_role',analyze)
    a,b=inputs(market(),b_input(),DAY)
    with pytest.raises(RuntimeError,match='B_failed'):seal_pair(a,b,tmp_path,DAY+':10:05',observed_cutoff=SEAL,current_signal=market()['current_signal'])
    assert not (tmp_path/'engine/decisions.sqlite').exists()

def test_worker_cannot_read_peer_or_connect(tmp_path):
    own=tmp_path/'A';peer=tmp_path/'B';own.mkdir();peer.mkdir();(peer/'memory').write_text('private')
    code='''import sys,socket,sqlite3,json
from pathlib import Path
sys.path.insert(0,sys.argv[1]);from worker import install_guard
install_guard(Path(sys.argv[2]));results=[]
for f in [lambda:Path(sys.argv[3]).read_text(),lambda:socket.create_connection(("127.0.0.1",9)),lambda:sqlite3.connect(sys.argv[3])]:
 try:f();results.append(False)
 except PermissionError:results.append(True)
print(json.dumps(results))'''
    p=subprocess.run([sys.executable,'-B','-c',code,str(ROOT/'runtime'),str(own),str(peer/'memory')],capture_output=True,text=True)
    assert p.returncode==0 and json.loads(p.stdout)==[True,True,True]

def test_store_atomic_immutable_and_crash_rolls_back(tmp_path):
    db=connect(tmp_path);x=dict(status='INTRADAY_OBSERVED')
    with db:append(db,DAY+':10:05',x);checkpoint(db,DAY+':10:05',dict(day=DAY,accounts={}))
    assert recorded(db,DAY+':10:05')==x
    with pytest.raises(sqlite3.IntegrityError):db.execute('UPDATE observations SET hash=?',('fake',))
    db.rollback()
    with pytest.raises(RuntimeError):
        with db:checkpoint(db,DAY+':12:30',dict(day=DAY,accounts={'bad':1}));raise RuntimeError('crash')
    assert latest(db)['accounts']=={}

def test_daily_b_source_cache_uses_private_copy():
    assert 'etf-dual-shadow-v3.1' not in (ROOT/'runtime/b_data.py').read_text()
    config=ROOT/'config'
    assert not config.is_symlink() and config.is_dir()
    assert config.stat().st_mode & 0o077 == 0
    for name in ('market-data.env','b-data.env'):
        path=config/name
        assert not path.is_symlink()
        if path.exists():
            assert path.is_file() and path.resolve().parent==config.resolve()
            assert path.stat().st_mode & 0o077 == 0

def test_macro_start_timestamp_is_not_misrepresented_as_receipt(tmp_path,monkeypatch):
    import b_data
    from etf.dual import sources
    old='2026-10-19T14:05:00+00:00'
    base=dict(input=dict(date='2026-10-19',cutoff=old,platform='Open-Dev-Society/OpenStock',valuations={'SMH':{},'QQQ':{}},macro={'fed_funds':dict(value=3.,as_of='2026-10-16',available_at=old,retrieved_at=old)}),health=[])
    monkeypatch.setattr(sources,'collect',lambda *a:base)
    class FailedSources:
        def get(self,*a):return '{}'
    out=b_data.collect(tmp_path,'2026-10-19',FailedSources());item=out['input']['macro']['fed_funds']
    assert item['collector_started_at']==old and item['available_at']>old
    assert item['as_of']=='2026-10-16' and item['value']==3.
    assert 'not publisher release' in item['timestamp_semantics']
