import copy,json,sys,sqlite3,subprocess,importlib.util,hashlib
from datetime import datetime,timezone,timedelta
from pathlib import Path
import pytest
from common import ROOT,read,encode,digest
from intraday_store import connect,recorded,append,checkpoint,latest
from helpers import DAY,NOW,SEAL,market,b_input,pair,raw_quote,P

@pytest.fixture
def runtime(tmp_path,monkeypatch):
    import run,daily_market,feeds,intraday_analysis,quotes,acquisition
    now=[datetime.fromisoformat(NOW)]
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return now[0] if tz is None else now[0].astimezone(tz)
    monkeypatch.setattr(run,'datetime',Clock);monkeypatch.setattr(run,'utcnow',lambda:now[0].isoformat())
    def daily(state,day,network,closing=False):
        result=market(day)
        if closing:
            result['completed_session']=day
            for rows in result['bars'].values():rows[-1]['date']=day
        return result
    monkeypatch.setattr(daily_market,'obtain',daily)
    def b(state,day,network):
        data=b_input(day);data['cutoff']=(now[0]-timedelta(seconds=3)).isoformat()
        directory=tmp_path/'B/raw';directory.mkdir(parents=True,exist_ok=True)
        for k,series in {'fed_funds':'DFF','dgs10':'DGS10','dgs2':'DGS2','t10y2y':'T10Y2Y','nfci':'NFCI','inflation_yoy':'CPIAUCSL'}.items():
            p=directory/(day+'-'+series+'.csv');p.write_text('fixture,not market data\n')
            data['macro'][k]=dict(value=1.,provider='fred',as_of='2026-10-16',available_at=data['cutoff'],source_url='https://fred.stlouisfed.org/series/'+series,methodology='test fixture',raw_sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        return dict(input=data,health=[])
    monkeypatch.setattr(feeds,'b_input',b)
    def seal(a,b,state,key,**kwargs):
        p=pair(key[:10],key[11:]);p['sealed_at']=(now[0]-timedelta(seconds=3)).isoformat();return p
    monkeypatch.setattr(intraday_analysis,'seal_pair',seal)
    def quote(*args,**kwargs):
        q=raw_quote()
        for kind in ('quotes','trades'):
            q['requests'][kind]['request_started_at']=(now[0]-timedelta(seconds=2)).isoformat();q['requests'][kind]['received_at']=now[0].isoformat()
            for x in q[kind][kind].values():x['t']=(now[0]-timedelta(seconds=1)).isoformat()
        return q
    original=quotes.validate
    monkeypatch.setattr(quotes,'validate',lambda raw,**kwargs:original(raw,**kwargs,require_evidence=False))
    def acquired(*args,**kwargs):
        try:return dict(status='PASS',quote=quotes.validate(quote(),sealed_at=kwargs['sealed_at'],now=now[0],protocol=P,raw_root=tmp_path),requests=[])
        except ValueError as exc:return dict(status='FAIL',reason=str(exc))
    monkeypatch.setattr(acquisition,'acquire',acquired)
    return run,connect(tmp_path),tmp_path,now

def test_pipeline_three_slots_sealed_then_quoted_then_one_close(runtime,monkeypatch):
    run,db,state,clock=runtime;results=[]
    for t in ['14:05:04','16:30:04','19:30:04']:
        clock[0]=datetime.fromisoformat(DAY+'T'+t+'+00:00');r=run.observe(db,state,clock[0]);assert r['status']=='INTRADAY_OBSERVED',r;results.append(r)
        duplicate=run.observe(db,state,clock[0]);assert duplicate['status']=='ALREADY_RECORDED' and duplicate['GET_attempts']==0
    ids=[(t['model'],t['decision_id']) for r in results for t in r['trades']];assert len(ids)==len(set(ids))
    assert sum(v['status']=='PASS' for v in results[0]['quality']['macro'].values())==6
    assert len(latest(db)['funding'])==1
    import intraday_analysis
    monkeypatch.setattr(intraday_analysis,'seal_pair',lambda *a,**k:pytest.fail('close must not produce a decision'))
    clock[0]=datetime.fromisoformat(DAY+'T20:20:00+00:00');closed=run.reconcile(db,state,clock[0]);assert closed['status']=='CLOSE_RECONCILED' and not closed['produced_new_decision'] and closed['simulated_trades']==0
    assert run.reconcile(db,state,clock[0])['status']=='CLOSE_ALREADY_RECORDED'
    assert len(db.execute('SELECT key FROM observations').fetchall())==4
    assert all(r['daily_return']<=0 for r in closed['curves'].values()) # costs must not disappear on first day

def test_bad_execution_quotes_cannot_create_account_checkpoint(runtime,monkeypatch):
    run,db,state,clock=runtime
    import quotes
    monkeypatch.setattr(quotes,'validate',lambda *a,**k:(_ for _ in ()).throw(ValueError('stale_fixture')))
    monkeypatch.setattr(run.time,'sleep',lambda *a:None)
    out=run.observe(db,state,clock[0]);assert out['status']=='BLOCKED' and latest(db) is None
    assert 'all_execution_quotes_rejected' in out['reason']
    assert run.observe(db,state,clock[0])['status']=='ALREADY_RECORDED'

def test_crash_claim_never_replays_with_new_quotes(runtime):
    run,db,state,clock=runtime;db.execute('INSERT INTO claims VALUES(?,?)',(DAY+':10:05',NOW));db.commit()
    with pytest.raises(ValueError,match='incomplete_claim'):run.observe(db,state,clock[0])
    assert latest(db) is None

def test_missed_slot_requires_review_no_retroactive_reconstruction(runtime):
    run,db,state,clock=runtime;clock[0]=datetime.fromisoformat(DAY+'T16:30:04+00:00')
    with pytest.raises(ValueError,match='missed_intraday'):run.observe(db,state,clock[0])
    assert (state/'review-hold.json').exists() and latest(db) is None

@pytest.mark.parametrize('when,expected',[('2026-10-20T14:05:00+00:00','10:05'),('2026-10-20T14:10:00+00:00',None),('2026-10-20T16:30:00+00:00','12:30'),('2026-10-20T19:30:00+00:00','15:30'),('2026-11-26T15:05:00+00:00',None),('2026-11-27T20:30:00+00:00',None),('2026-11-02T15:05:00+00:00','10:05')])
def test_calendar_window_holiday_halfday_DST(when,expected):
    from run import slot_at
    assert slot_at(datetime.fromisoformat(when))==expected

def test_total_budget_shared_across_providers_and_data_host_order_path_denied(tmp_path):
    from feeds import MarketOnly
    db=connect(tmp_path);db.execute('INSERT INTO network VALUES(?,?,?)',(DAY,'fred',32));db.commit()
    with pytest.raises(RuntimeError,match='budget'):MarketOnly(db,DAY).get('https://data.alpaca.markets/v2/stocks/quotes/latest')
    with pytest.raises(PermissionError,match='path_denied'):MarketOnly(db,DAY).get('https://data.alpaca.markets/v2/orders')

def test_no_authorization_means_no_scheduled_execution():
    from run import require_authorization
    with pytest.raises((FileNotFoundError,ValueError)):require_authorization(datetime.now(timezone.utc))

def test_install_refuses_failed_phase1_before_any_service_change(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('v32_install',ROOT/'install.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(module,'ROOT',tmp_path);(tmp_path/'outputs').mkdir();(tmp_path/'outputs/phase1-acceptance.json').write_text('{"status":"FAIL","deploy_allowed":false}')
    monkeypatch.setattr(module.subprocess,'run',lambda *a,**k:pytest.fail('failed acceptance must not touch launchctl'))
    with pytest.raises(ValueError,match='phase1_not_passed'):module.install()
    assert not (tmp_path/'config/shadow-authorization.json').exists()

def test_failed_live_probe_replaces_old_pass_and_blocks_deployment(tmp_path,monkeypatch):
    import run,quotes,acquisition
    monkeypatch.setattr(run,'ROOT',tmp_path);(tmp_path/'outputs').mkdir();p=tmp_path/'outputs/quotes-live-acceptance.json';p.write_text('{"status":"PASS"}')
    monkeypatch.setattr(quotes,'keys',lambda:{})
    monkeypatch.setattr(acquisition,'acquire',lambda *a,**k:(_ for _ in ()).throw(PermissionError('test_auth_denied')))
    monkeypatch.setattr(run.time,'sleep',lambda *a:None)
    result=run.quote_probe(connect(tmp_path/'state'),tmp_path/'state',datetime.fromisoformat(NOW))
    assert result['status']=='FAIL' and read(p)['status']=='FAIL'
    assert result['critical_failures']==['LIVE_QUOTE_READ_OR_VALIDATION_FAILED:PermissionError']
