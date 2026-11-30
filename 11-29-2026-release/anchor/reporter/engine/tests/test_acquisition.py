import copy,json,urllib.error
from datetime import datetime,timedelta
import pytest
from helpers import P,SEAL
from acquisition import acquire
from quotes import validate

@pytest.fixture
def harness(tmp_path):
    seal=datetime.fromisoformat(SEAL);elapsed=[0.];calls=[]
    protocol=copy.deepcopy(P);protocol['quote_acquisition']=dict(max_requests_per_window=4,max_wait_seconds=45,trade_probe_offsets_seconds=[10,25,40])
    class Net:
        behavior=None
        def get(self,url,headers=None,*,timeout=15):
            assert timeout<=15;kind='trades' if '/trades/' in url else 'quotes';calls.append((kind,elapsed[0],timeout))
            if self.behavior:
                result=self.behavior(kind,len(calls))
                if isinstance(result,BaseException):raise result
                if result is not None:return result
            event=(seal+timedelta(seconds=elapsed[0]-.1)).isoformat()
            fields=dict(p=100.,s=10) if kind=='trades' else dict(bp=99.,ap=101.,bs=10,**{'as':10})
            return json.dumps({kind:{s:dict(t=event,**fields) for s in ('SMH','QQQ','TQQQ')}})
    net=Net()
    def run(folder=None,**kwargs):
        return acquire(net,folder or tmp_path/'attempt',sealed_at=SEAL,window_end=(seal+timedelta(seconds=kwargs.pop('end',300))).isoformat(),protocol=protocol,credential_loader=lambda:{},clock=lambda:seal+timedelta(seconds=elapsed[0]),monotonic=lambda:elapsed[0],sleeper=lambda seconds:elapsed.__setitem__(0,elapsed[0]+seconds),**kwargs)
    return run,net,calls,elapsed,seal,tmp_path,protocol

def stale(kind,seal):
    fields=dict(p=100.,s=10) if kind=='trades' else dict(bp=99.,ap=101.,bs=10,**{'as':10})
    return json.dumps({kind:{s:dict(t=(seal-timedelta(seconds=1)).isoformat(),**fields) for s in ('SMH','QQQ','TQQQ')}})

def test_waits_for_trade_then_fetches_quote_and_keeps_original_seal(harness):
    run,net,calls,elapsed,seal,tmp,p=harness
    net.behavior=lambda kind,n:stale(kind,seal) if n==1 else None
    out=run();assert out['status']=='PASS' and out['GET_attempts']==3
    assert [k for k,_,_ in calls]==['trades','trades','quotes'] and calls[1][1]==25
    assert out['sealed_at']==SEAL and all(x['qualified_wait_seconds']==25 for x in out['per_symbol'].values())
    validate(out['source_package'],sealed_at=SEAL,now=seal+timedelta(seconds=25),protocol=p,raw_root=tmp)

def test_no_new_trades_uses_three_polls_and_reserves_quote_budget(harness):
    run,net,calls,elapsed,seal,_,_=harness;net.behavior=lambda k,n:stale(k,seal)
    out=run();assert out['status']=='FAIL' and out['GET_attempts']==3 and elapsed[0]==40
    assert all(k=='trades' for k,_,_ in calls) and 'quote' not in out

def test_short_deadline_performs_no_request(harness):
    run,_,calls,elapsed,_,_,_=harness;out=run(end=5)
    assert out['status']=='FAIL' and out['reason']=='bounded_wait_timeout' and not calls

@pytest.mark.parametrize('error',[urllib.error.URLError('fixture only'),TimeoutError()])
def test_transient_network_error_retry_bounded(harness,error):
    run,net,calls,*_=harness;net.behavior=lambda k,n:error if n==1 else None
    out=run();assert out['status']=='PASS' and len(calls)==3 and out['requests'][0]['error_type']

@pytest.mark.parametrize('code',[401,403,429])
def test_auth_or_rate_denial_never_hammers(harness,code):
    run,net,calls,*_=harness
    net.behavior=lambda k,n:urllib.error.HTTPError('https://data.alpaca.markets/',code,'fixture',{},None)
    out=run();assert out['status']=='FAIL' and len(calls)==1

def test_mismatched_quote_trade_times_remain_rejected(harness):
    run,net,calls,elapsed,seal,_,_=harness
    elapsed[0]=10
    def wrong(kind,n):
        if kind=='quotes':
            return json.dumps({'quotes':{s:dict(t=(seal+timedelta(seconds=1)).isoformat(),bp=99,ap=101,bs=10,**{'as':10}) for s in ('SMH','QQQ','TQQQ')}})
    net.behavior=wrong
    out=run();assert out['status']=='FAIL' and len(calls)==4 and out['reason']=='quote_trade_clock_skew'

def test_duplicate_claim_refuses_before_network(harness):
    run,_,calls,*_=harness;assert run()['status']=='PASS';n=len(calls)
    with pytest.raises(FileExistsError):run()
    assert len(calls)==n

def test_request_past_deadline_never_accepted(harness):
    run,net,calls,elapsed,*_=harness
    def late(kind,n):elapsed[0]+=40
    net.behavior=late
    out=run();assert out['status']=='FAIL' and not out['deadline_pass'] and 'quote' not in out

def test_missing_trade_time_safe_rejection(harness):
    run,net,calls,*_=harness;net.behavior=lambda k,n:json.dumps({'trades':{'SMH':{'p':100,'s':1}}})
    out=run();assert out['status']=='FAIL' and len(calls)==3

def test_future_trade_is_never_used(harness):
    run,net,calls,elapsed,seal,*_=harness
    net.behavior=lambda k,n:json.dumps({'trades':{s:dict(t=(seal+timedelta(seconds=100)).isoformat(),p=100,s=1) for s in ('SMH','QQQ','TQQQ')}})
    out=run();assert out['status']=='FAIL' and all(k=='trades' for k,_,_ in calls)
