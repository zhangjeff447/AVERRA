import hashlib,json
from pathlib import Path
import test_integration as fixtures
from etf import service_reports as reports,history
from etf.journal import Journal
from etf.cycle import POLICY
from agent_ops import Operations


def test_fallback_trend_does_not_overwrite_daily_report_identity(tmp_path,monkeypatch):
    root=tmp_path/'agent';(root/'etf').mkdir(parents=True)
    policy=(Path(reports.__file__).parent/'policy.json').read_bytes()
    (root/'etf/policy.json').write_bytes(policy)
    state=tmp_path/'state';state.mkdir()
    j=Journal(state/'v1_state.sqlite');j.bind_account('a'*64);j.db.close()
    cfg=dict(deployment_authorized=True,policy_hash=hashlib.sha256(policy).hexdigest(),credential_config='fixture',account_hash='a'*64,shared_executor_lock=str(tmp_path/'executor.lock'))
    (tmp_path/'config').mkdir();(tmp_path/'config/runtime.json').write_text(json.dumps(cfg))
    (state/'live_execution_state.json').write_text('{"trading_halted":false}')
    class Adapter:
        def __init__(self,*args,**kwargs):self.transport=type('Transport',(),{'calls':[]})()
    class Broker:
        def __init__(self,*args,**kwargs):pass
        def read(self):return fixtures.raw()
    monkeypatch.setattr(reports,'Broker',Broker)
    monkeypatch.setattr(reports,'latest_result',lambda *args:{})
    monkeypatch.setattr(reports,'configure_sender',lambda *args:None)
    monkeypatch.setattr(history,'signal',lambda *args,**kwargs:fixtures.sig())
    from tools import report_only
    monitor=[]
    def append(text,*args):monitor.append(1);return text,dict(status='OK')
    monkeypatch.setattr(report_only,'append_to',append)
    sent=[]
    def sender(text,adapter):sent.append(text);return dict(state='SENT',message_id=123)
    at=fixtures.NOW.replace(hour=19,minute=31)
    assert reports.run(root,at,adapter_factory=Adapter,sender=sender)==0
    store=Operations(state/'operations.sqlite')
    try:
        key='holdings:'+at.astimezone(reports.ET).date().isoformat()
        assert store.message(key)['state']=='SENT'
        assert store.message('sma'+str(POLICY['slow_ma_period'])) is None
    finally:store.close()
    assert monitor==[1] and len(sent)==1
    assert reports.run(root,at,adapter_factory=Adapter,sender=sender)==0
    assert monitor==[1] and len(sent)==1
