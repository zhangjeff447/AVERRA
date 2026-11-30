from datetime import datetime,timezone
from research import community_morning as m

def test_once_and_names(tmp_path,monkeypatch):
    (tmp_path/'state/discord-e').mkdir(parents=True)
    view=dict(status='READY',posted_at='2026-11-27T12:16:00-05:00',report_day='2026-11-26',items=[dict(speaker='给瘸子代言的叔',symbol='QQQ',opinion='暂不开仓，等站回650。')])
    monkeypatch.setattr(m,'collect',lambda *a:([],view))
    sent=[]
    def sender(t):sent.append(t);return {'status':'SENT','message_id':1}
    now=datetime(2026,11,28,14,tzinfo=timezone.utc)
    assert m.run(tmp_path,now,sender)['status']=='SENT'
    assert m.run(tmp_path,now,sender)['status']=='ALREADY_ATTEMPTED'
    assert len(sent)==1 and '大叔' in sent[0] and 'Agent E' not in sent[0]

def test_unknown_never_blind_resends(tmp_path,monkeypatch):
    (tmp_path/'state/discord-e').mkdir(parents=True)
    monkeypatch.setattr(m,'collect',lambda *a:([],dict(status='READY',posted_at='yesterday',report_day='2026-11-26',items=[])))
    assert m.run(tmp_path,sender=lambda t:{'status':'UNKNOWN'})['status']=='UNKNOWN'
    assert m.run(tmp_path,sender=lambda t:1/0)['status']=='ALREADY_ATTEMPTED'
