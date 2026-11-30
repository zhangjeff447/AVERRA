import copy,json,hashlib
from datetime import datetime
from pathlib import Path
import pytest
from helpers import raw_quote,P,SEAL,NOW
from quotes import validate,keys,get_package

def check(q,**kwargs):return validate(q,sealed_at=SEAL,now=kwargs.get('now',NOW),protocol=P,raw_root=Path.cwd(),require_evidence=False)

def test_post_seal_prices_and_recorded_latency():
    q=check(raw_quote());assert set(q['symbols'])=={'SMH','QQQ','TQQQ'}
    assert q['symbols']['QQQ']['quotes_latency_seconds']==1 and q['feed']=='iex'

@pytest.mark.parametrize('case',['preseal','future','naive','old','feed','currency','source','cross','zero_size','nan','bool','symbol','request_before','receive_before','wrong_path','wrong_feed_query','skew'])
def test_bad_quotes_never_qualify(case):
    q=raw_quote();x=q['quotes']['quotes']['QQQ']
    if case=='preseal':x['t']='2026-10-20T14:05:00+00:00'
    elif case=='future':x['t']='2026-10-20T14:05:05+00:00'
    elif case=='naive':x['t']='2026-10-20T14:05:03'
    elif case=='old':
        with pytest.raises(ValueError):check(q,now='2026-10-20T14:07:05+00:00')
        return
    elif case=='feed':q['feed']='delayed_sip'
    elif case=='currency':q['currency']='CAD'
    elif case=='source':q['provider']='unknown'
    elif case=='cross':x['bp']=200
    elif case=='zero_size':x['bs']=0
    elif case=='nan':x['ap']=float('nan')
    elif case=='bool':x['ap']=True
    elif case=='symbol':del q['quotes']['quotes']['SMH']
    elif case=='request_before':q['requests']['quotes']['request_started_at']='2026-10-20T14:05:00+00:00'
    elif case=='receive_before':q['requests']['quotes']['received_at']='2026-10-20T14:05:01+00:00'
    elif case=='wrong_path':q['requests']['quotes']['url']=q['requests']['quotes']['url'].replace('/quotes/latest','/orders')
    elif case=='wrong_feed_query':q['requests']['quotes']['url']=q['requests']['quotes']['url'].replace('feed=iex','feed=sip')
    elif case=='skew':
        q['requests']['quotes']['received_at']='2026-10-20T14:05:30+00:00';q['requests']['trades']['received_at']='2026-10-20T14:05:30+00:00';x['t']='2026-10-20T14:05:25+00:00'
        with pytest.raises(ValueError):check(q,now='2026-10-20T14:05:30+00:00')
        return
    with pytest.raises(ValueError):check(q)

@pytest.mark.parametrize('now',['2026-10-20T20:05:04+00:00','2026-11-26T15:05:04+00:00'])
def test_market_closed_holiday_rejected(now):
    with pytest.raises(ValueError,match='outside_regular'):check(raw_quote(),now=now)

def test_raw_evidence_tampering_denied(tmp_path):
    q=raw_quote()
    for k in ('quotes','trades'):
        p=tmp_path/(k+'.raw');p.write_text(json.dumps(q[k]));q['requests'][k].update(raw_path=str(p),raw_sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    validate(q,sealed_at=SEAL,now=NOW,protocol=P,raw_root=tmp_path)
    Path(q['requests']['quotes']['raw_path']).write_text('{}')
    with pytest.raises(ValueError,match='evidence'):validate(q,sealed_at=SEAL,now=NOW,protocol=P,raw_root=tmp_path)

def test_no_credential_reuse_and_private_file_required(tmp_path,monkeypatch):
    import quotes
    monkeypatch.setattr(quotes,'ROOT',tmp_path)
    with pytest.raises(ValueError,match='MISSING'):keys()
    p=tmp_path/'config/market-data.env';p.parent.mkdir();p.write_text('ETF_V32_ALPACA_KEY_ID=fixture-key\nETF_V32_ALPACA_SECRET_KEY=fixture-secret\n');p.chmod(0o644)
    with pytest.raises(ValueError,match='not_private'):keys()
    p.chmod(0o600);assert set(keys())=={'APCA-API-KEY-ID','APCA-API-SECRET-KEY'}
