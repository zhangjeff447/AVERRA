from datetime import datetime, timedelta
import json

from entry_observation import capture, score, ET

OPEN = datetime(2026,11,24,9,30,tzinfo=ET)
AT = OPEN + timedelta(minutes=42)
AFTER = OPEN.replace(hour=16,minute=30)


def make_bars(closes):
    return [dict(t=(OPEN+timedelta(minutes=5*i)).isoformat(),o=c,h=c,l=c,c=c,v=100)
            for i,c in enumerate(closes)]


def test_excludes_incomplete_bar_and_rejects_missing_bar():
    bars=make_bars([10]*6+[11,9,50])
    assert score(bars,AT,OPEN)['status']=='FELL_BACK'
    assert score(bars[:7]+bars[8:],AT,OPEN)['status']=='DATA_UNAVAILABLE'
    assert score(make_bars([10]*6+[11,12]),AT,OPEN)['status']=='HELD_ABOVE'


def test_capture_only_after_close_and_uses_first_candidate(tmp_path):
    cycles=tmp_path/'cycles.jsonl'
    entries=[dict(mode='LIVE',entry_observation_schema=1,tick=at.isoformat(),
                  decision=dict(quant_entry_observation=dict(at=at.isoformat(),symbols=['AMD'])))
             for at in (AT+timedelta(minutes=1), AT)]
    cycles.write_text(''.join(json.dumps(row)+'\n' for row in entries))
    calls=[]
    def fetch(symbols,start,end,**kwargs):
        calls.append(symbols)
        bars=make_bars([10]*6+[11,9]+[50]*10)
        return {s:bars for s in symbols},['evidence']
    def write(path,data):
        path.write_text(json.dumps(data))
    capture(tmp_path,AT,write,fetch=fetch)
    assert calls==[]
    capture(tmp_path,AFTER,write,fetch=fetch)
    capture(tmp_path,AFTER,write,fetch=fetch)
    assert calls==[{'AMD','SOXX','SMH'}]
    row,=json.loads((tmp_path/'entry-observation-2026-11-24.json').read_text())['entries']
    assert row['candidate_at']==AT.isoformat()
    assert row['setup']['status']=='FELL_BACK'
    assert row['next_30m_bp']==0


def test_no_candidates_distinguished_from_uninstrumented_log(tmp_path):
    source=tmp_path/'cycles.jsonl'
    row=dict(mode='LIVE',tick=AT.isoformat(),decision={})
    source.write_text(json.dumps(row)+'\n')
    def write(path, data):
        path.write_text(json.dumps(data))
    def fetch(*args,**kwargs):
        raise AssertionError('no entry warrants a fetch')
    capture(tmp_path,AFTER,write,fetch=fetch)
    assert len(list(tmp_path.iterdir()))==1
    source.write_text(json.dumps(dict(row,entry_observation_schema=1))+'\n')
    capture(tmp_path,AFTER,write,fetch=fetch)
    result=json.loads((tmp_path/'entry-observation-2026-11-24.json').read_text())
    assert result['status']=='NO_QUALIFIED_ENTRIES'
