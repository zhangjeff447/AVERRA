from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import sqlite3

from ledger import read_seal
from research import polymarket_themes as themes, prediction_agent as agent
from research.polymarket_budget import REQUESTS_PER_WINDOW, reserve


NOW=datetime.fromisoformat('2026-11-10T10:05:15-05:00')
DAY='2026-11-10'
SLOT='10:05'


def event(question,slug):
    return dict(title=question,slug=slug,active=True,closed=False,markets=[
        dict(question=question,active=True,closed=False,enableOrderBook=True,conditionId='0x'+'a'*64,
             endDate=(NOW+timedelta(days=2)).isoformat(),outcomes=json.dumps(['No','Yes']),
             clobTokenIds=json.dumps(['2','1']),description='Rule for the stated event')])


def test_discovery_requires_topic_match_and_exact_active_binary_contract():
    irrelevant=event('Will a soccer team win?', 'sports')
    chip=event('Will Cerebras beat quarterly earnings?', 'chip-earnings')
    policy=event('Will the U.S. impose tariffs?', 'tariff')
    macro=event('Will CPI rise by 3%?', 'cpi')
    chip['markets'].insert(0,dict(chip['markets'][0],closed=True,question='NVIDIA closed market'))
    for name, expected in (('chips',chip),('policy',policy),('macro',macro)):
        selected=themes.discover(name,[irrelevant,chip,policy,macro],NOW)
        assert selected['slug']==expected['slug'] and selected['token']=='1'


def test_three_themes_are_retained_and_quote_quality_is_enforced(tmp_path,monkeypatch):
    database=tmp_path/'engine/state/shadow.sqlite'
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE network(day TEXT, provider TEXT, n INT, PRIMARY KEY(day,provider))')
        db.execute('INSERT INTO network VALUES(?,?,?)',(DAY,'existing',32))
    feeds={'earnings':event('Will AMD beat quarterly earnings?', 'amd'),
           'trade-war':event('Will the U.S. impose tariffs?', 'tariffs'),
           'inflation':event('Will CPI be higher?', 'cpi')}
    feeds['trade-war']['markets'][0]['clobTokenIds']=json.dumps(['4','3'])
    monkeypatch.setattr(themes,'list_events',lambda tag:[feeds[tag]])
    monkeypatch.setattr(themes,'order_book',lambda token,*args,**kwargs:dict(
        observed_at=NOW.isoformat(),fetched_at=NOW.isoformat(),spread=.02,midpoint=.92,
        bid_size_shares=80 if token=='3' else 200,ask_size_shares=200))
    rows=themes.collect(tmp_path,DAY,SLOT,clock=lambda:NOW)
    assert [r['facts']['category'] for r in rows]==['股市／AI与半导体','商品／市场政策','宏观经济']
    assert [r['facts']['status'] for r in rows]==['OBSERVATION_ONLY','QUALITY_UNVERIFIED','OBSERVATION_ONLY']
    assert rows[1]['facts']['quality_reasons']==['INSUFFICIENT_DEPTH']
    assert rows[1]['facts']['contracts_checked']==1
    assert 'yes_price' not in rows[1]['facts'] and all(r['facts']['notice'] is None for r in rows)
    assert themes.collect(tmp_path,DAY,SLOT,clock=lambda:NOW)==rows
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT SUM(n) FROM network').fetchone()[0]==32
    with sqlite3.connect(tmp_path/'state/polymarket/request-budget.sqlite') as db:
        assert db.execute('SELECT n FROM windows WHERE day=? AND slot=?',(DAY,SLOT)).fetchone()==(6,)


def test_failed_primary_uses_ranked_backup_after_all_primary_reads(tmp_path,monkeypatch):
    feeds={}
    for n,(tag,question) in enumerate((('earnings','Will AMD beat earnings?'),
                                      ('trade-war','Will the U.S. impose tariffs?'),
                                      ('inflation','Will CPI exceed 3%?'))):
        primary=event(question,tag)
        primary['markets'][0].update(conditionId='0x'+str(n+1)*64,
            clobTokenIds=json.dumps([str(100+n),str(10+n)]),spread=.02,liquidityClob=1000)
        backup=event(question,tag+'-backup')
        backup['markets'][0].update(conditionId='0x'+str(n+4)*64,
            clobTokenIds=json.dumps([str(200+n),str(20+n)]),spread=.03,liquidityClob=500)
        feeds[tag]=[backup,primary]
    calls=[]
    def book(token,*args,**kwargs):
        calls.append(token)
        return dict(observed_at=NOW.isoformat(),fetched_at=NOW.isoformat(),
                    spread=.02,midpoint=.65,bid_size_shares=200,
                    ask_size_shares=50 if token.startswith('1') else 200)
    monkeypatch.setattr(themes,'list_events',lambda tag:feeds[tag])
    monkeypatch.setattr(themes,'order_book',book)
    rows=themes.collect(tmp_path,DAY,SLOT,clock=lambda:NOW)
    assert set(calls[:3])=={'10','11','12'} and set(calls[3:])=={'20','21','22'}
    assert all(r['facts']['status']=='OBSERVATION_ONLY' and r['facts']['contracts_checked']==2 for r in rows)
    assert all('-backup' in r['source_url'] for r in rows)
    assert reserve(tmp_path,DAY,SLOT)  # Last request remains available for the taker-trade batch.
    assert not reserve(tmp_path,DAY,SLOT)


def test_polymarket_cap_is_atomic_and_isolates_each_window(tmp_path):
    with ThreadPoolExecutor(max_workers=6) as pool:
        attempts=list(pool.map(lambda _:reserve(tmp_path,DAY,SLOT),range(REQUESTS_PER_WINDOW+12)))
    assert sum(attempts)==REQUESTS_PER_WINDOW
    assert not reserve(tmp_path,DAY,SLOT)
    assert reserve(tmp_path,DAY,'12:30')
    assert reserve(tmp_path,DAY,'15:30')


def test_agent_c_seals_separate_output_and_reuses_it(tmp_path,monkeypatch):
    monkeypatch.setattr(agent,'collect_announcements',lambda *args:[])
    monkeypatch.setattr(agent,'collect_themes',lambda *args:[dict(
        id='expectation:B:theme:macro',role='B',facts={'label':'CPI'})])
    deadline=NOW.timestamp()+240
    assert agent.execute(tmp_path,DAY,'12:30',deadline=deadline,clock=lambda:NOW)==[]
    rows=agent.execute(tmp_path,DAY,SLOT,deadline=deadline,clock=lambda:NOW)
    assert rows[0]['role']=='C' and rows[0]['id']=='expectation:C:theme:macro'
    path=tmp_path/'state/polymarket/agent-c'/DAY/'10-05.json'
    assert read_seal(path)['payload']['evidence']==rows
    monkeypatch.setattr(agent,'collect_themes',lambda *args:[])
    assert agent.execute(tmp_path,DAY,SLOT,deadline=deadline,clock=lambda:NOW)==rows


def test_support_uses_taker_side_and_excludes_old_future_and_other_contracts():
    stamp=int(NOW.timestamp())
    fill=lambda side,outcome,size,**kw:dict(
        {'condition_id':'one','timestamp':stamp,'side':side,'outcome':outcome,'size':size},**kw)
    fills=[fill('BUY','Yes',30),fill('SELL','No',30),fill('SELL','No',20),
           fill('BUY','No',10),fill('SELL','Yes',10),fill('BUY','No',300,timestamp=stamp+1),
           fill('BUY','No',300,timestamp=stamp-10_801),fill('BUY','No',300,condition_id='two')]
    assert agent.trade_support(fills,'one',NOW)==dict(fills=5,shares=100,yes_share=.8)
    assert agent.trade_support(fills[:4],'one',NOW)['yes_share'] is None
    assert agent.joint_view(.72,.8)=='同向偏是'
    assert agent.joint_view(.32,.8)=='价格与成交分歧'
    assert agent.joint_view(.32,.2)=='同向偏否'
    assert agent.joint_view(.72,None)=='成交待核实'


def test_agent_c_seals_joint_price_and_trade_view(tmp_path,monkeypatch):
    row=dict(id='expectation:B:theme:macro',role='B',condition_id='one',
             facts=dict(label='CPI',status='OBSERVATION_ONLY',yes_price=.71,observed_at=NOW.isoformat()))
    monkeypatch.setattr(agent,'collect_announcements',lambda *args:[])
    monkeypatch.setattr(agent,'collect_themes',lambda *args:[row])
    monkeypatch.setattr(agent,'reserve',lambda *args,**kwargs:1)
    monkeypatch.setattr(agent,'recent_taker_trades',lambda conditions:dict(data=[
        dict(condition_id=conditions[0],timestamp=int(NOW.timestamp()),side='SELL',outcome='No',size=22)
        for _ in range(5)]))
    result=agent.execute(tmp_path,DAY,SLOT,deadline=NOW.timestamp()+240,clock=lambda:NOW)
    assert result[0]['facts']['joint_view']=='同向偏是'
    assert result[0]['facts']['trade_support']==dict(fills=5,shares=110,yes_share=1.0)
    assert result[0]['facts']['trade_sample_checked'] is True


def test_late_window_keeps_scheduled_fomc_and_records_timing(tmp_path,monkeypatch):
    """10:05 regression: with ~100s left, the scheduled FOMC/Nvidia contracts and the
    taker sample still run; only the open-ended themes are deferred."""
    fomc=dict(id='expectation:B:fomc-2026-12-09',role='B',condition_id='one',kind='prediction_market_expectation',
              facts=dict(label='美联储本次加息 25 基点',status='WATCH',yes_price=.865,observed_at=NOW.isoformat()))
    called=[]
    monkeypatch.setattr(agent,'collect_announcements',lambda *args:called.append('fomc') or [fomc])
    monkeypatch.setattr(agent,'collect_themes',lambda *args:called.append('themes') or [])
    monkeypatch.setattr(agent,'reserve',lambda *args,**kwargs:1)
    monkeypatch.setattr(agent,'recent_taker_trades',lambda conditions:dict(data=[
        dict(condition_id=conditions[0],timestamp=int(NOW.timestamp()),side='BUY',outcome='Yes',size=40)
        for _ in range(5)]))
    rows=agent.execute(tmp_path,DAY,SLOT,deadline=NOW.timestamp()+100,clock=lambda:NOW)
    assert called==['fomc']
    assert rows[0]['id']=='expectation:C:fomc-2026-12-09' and rows[0]['facts']['joint_view']=='同向偏是'
    sealed=read_seal(tmp_path/'state/polymarket/agent-c'/DAY/'10-05.json')['payload']
    assert sealed['failures']==['three_themes:WINDOW_BUDGET']
    assert sealed['timing']['remaining_at_start']==100 and sealed['timing']['scheduled_announcements_remaining']==100


def test_too_late_window_skips_everything_without_network(tmp_path,monkeypatch):
    monkeypatch.setattr(agent,'collect_announcements',lambda *args:(_ for _ in ()).throw(AssertionError('no fetch')))
    monkeypatch.setattr(agent,'collect_themes',lambda *args:(_ for _ in ()).throw(AssertionError('no fetch')))
    assert agent.execute(tmp_path,DAY,SLOT,deadline=NOW.timestamp()+50,clock=lambda:NOW)==[]
    sealed=read_seal(tmp_path/'state/polymarket/agent-c'/DAY/'10-05.json')['payload']
    assert sealed['failures']==['scheduled_announcements:WINDOW_BUDGET','three_themes:WINDOW_BUDGET']
