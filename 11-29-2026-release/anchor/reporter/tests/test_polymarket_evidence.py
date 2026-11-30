from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'research'),str(ROOT/'engine/frozen')]
from debate import CLAIMS, run
from ledger import read_seal
from reporting import DETAIL_BREAK, message
from research import polymarket_evidence as market
from sender import review_blocks


EVENT=market.WATCH[0]
CONTRACT=dict(condition_id=EVENT['condition'], outcomes={'Yes':'1','No':'2'},
              closed=False,settled_outcome=None,source_url='https://polymarket.com/event/'+EVENT['slug'],rules='fixture')
FIRST=datetime.fromisoformat('2026-11-17T10:05:10-05:00')
SECOND=datetime.fromisoformat('2026-11-17T12:30:10-05:00')
THIRD=datetime.fromisoformat('2026-11-17T15:30:10-05:00')


def book(at,price=.93,*,spread=.02,depth=150,age=3):
    return dict(observed_at=(at-timedelta(seconds=age)).isoformat(),fetched_at=at.isoformat(),
                midpoint=price,spread=spread,bid_size_shares=depth,ask_size_shares=depth)


def locked():
    first=market.observe(EVENT,CONTRACT,book(FIRST),{},FIRST)
    return market.observe(EVENT,CONTRACT,book(SECOND),first,SECOND)


def test_two_fresh_observations_and_reversal():
    state=locked()
    assert state['status']==state['notice']=='LOCKED'
    assert state['active_lock']['locked_at']==SECOND.isoformat()
    stale=market.observe(EVENT,CONTRACT,book(THIRD,price=.1,age=90),state,THIRD)
    assert stale['active_lock']==state['active_lock'] and stale['notice'] is None
    withdrawn=market.observe(EVENT,CONTRACT,book(THIRD,price=.1),state,THIRD)
    assert withdrawn['notice']=='WITHDRAWN' and withdrawn['active_lock'] is None
    assert state['active_lock']['side']=='Yes'


def test_single_shallow_wide_or_outdated_observation_cannot_lock():
    first=market.observe(EVENT,CONTRACT,book(FIRST),{},FIRST)
    assert first['active_lock'] is None
    for weak in (book(SECOND,spread=.06),book(SECOND,depth=10),book(SECOND,age=90)):
        assert market.observe(EVENT,CONTRACT,weak,first,SECOND)['status']=='QUALITY_UNVERIFIED'
    previous=dict(first,observed_at=(FIRST-timedelta(days=3)).isoformat())
    assert market.observe(EVENT,CONTRACT,book(SECOND),previous,SECOND)['active_lock'] is None


def test_announcement_cutoff_and_resolved_outcome_are_separate():
    release=datetime.fromisoformat(EVENT['release'])
    state=locked()
    assert market.observe(EVENT,CONTRACT,book(release),state,release)['status']=='AWAITING_SETTLEMENT'
    result=market.observe(EVENT,dict(CONTRACT,closed=True,settled_outcome='No'),None,state,release)
    assert (result['notice'],result['matches_lock'])==('SETTLED',False)


def test_collection_seals_each_window_when_core_network_cap_is_full(tmp_path):
    path=tmp_path/'engine/state/shadow.sqlite'
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE network(day TEXT, provider TEXT, n INT, PRIMARY KEY(day,provider))')
        db.execute("INSERT INTO network VALUES('2026-11-17','other',32)")
    day='2026-11-17'
    with patch.object(market,'event_markets',return_value=[CONTRACT]) as event,patch.object(market,'order_book') as order:
        order.return_value=book(FIRST)
        assert market.collect(tmp_path,day,'10:05',clock=lambda:FIRST)[0]['facts']['candidate']=='Yes'
        order.return_value=book(SECOND)
        rows=market.collect(tmp_path,day,'12:30',clock=lambda:SECOND)
        assert rows[0]['facts']['notice']=='LOCKED'
        assert market.collect(tmp_path,day,'12:30',clock=lambda:SECOND)==rows
        order.return_value=book(THIRD)
        assert market.collect(tmp_path,day,'15:30',clock=lambda:THIRD)[0]['facts']['status']=='LOCKED'
        assert event.call_count==order.call_count==3
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT SUM(n) FROM network').fetchone()[0]==32
    first=tmp_path/'state/polymarket'/EVENT['key']/day/'10-05.json'
    assert read_seal(first)['payload']['facts']['notice'] is None


def test_debate_keeps_initial_drafts_separate_and_renders_only_verified_impact(tmp_path):
    folder=ROOT/'engine/state/analysis/2026-11-09/15-30'
    pair=json.loads((folder/'sealed-pair.json').read_text())
    review=json.loads((folder/'conclusion-review.json').read_text())
    facts=dict(locked(),label=EVENT['label'])
    prediction=dict(id='expectation:C:fixture',role='C',scope=['QQQ','SMH'],kind='prediction_market_expectation',
                    origin_id='venue',available_at=SECOND.isoformat(),facts=facts)
    crosscheck=dict(id='a:chip-breadth',role='A',scope=['SMH'],kind='top_holdings_financials',
                    origin_id='issuer',as_of='2026-11-17')
    bare=dict(symbol='QQQ',view='RISK_DOWN',reason='仅赔率',evidence_ids=[prediction['id']])
    supported=dict(symbol='SMH',view='MIXED',reason='财报预期与持仓分化',
                   evidence_ids=[prediction['id'],crosscheck['id']])
    coverage=dict(id='coverage:C:polymarket:policy',role='C',kind='prediction_market_coverage',
                  facts=dict(label='政治政策',category='政治政策',notice=None,status='NO_MATCHING_CONTRACT'))
    rejected=dict(id='coverage:C:polymarket:macro',role='C',kind='prediction_market_coverage',
                  facts=dict(label='CPI',category='宏观经济',notice=None,status='QUALITY_UNVERIFIED',
                             contracts_checked=2,quality_reasons=['INSUFFICIENT_DEPTH','INSUFFICIENT_DEPTH','SPREAD_TOO_WIDE']))

    def model(role,phase,context,schema,deadline):
        ids={row['id'] for row in context['evidence']}
        assert not {coverage['id'],rejected['id']}&ids
        if role=='JUDGE':
            assert 'prediction_assessment' in schema['required']
            return dict(findings=[dict(claim_id=c,verdict='UNRESOLVED',favored_role='NEITHER',
                evidence_ids=[],reason='fixture',remaining_uncertainty='fixture') for c in CLAIMS],
                summary='fixture',prediction_assessment=[bare,supported])
        # v3: A and B see Agent C from the first round, with the usage rule...
        assert prediction['id'] in ids
        assert 'Agent C is an independent prediction-market analyst' in context['prediction_guidance']
        # ...but still not each other's own evidence before the revision.
        if phase=='initial':
            assert (crosscheck['id'] in ids) == (role=='A')
        return dict(role=role,phase=phase,claims=[dict(id=c,stance='UNRESOLVED',
            evidence_ids=[],reason='fixture') for c in CLAIMS],requests=[],summary='fixture',
            revisions=[dict(claim_id=c,previous_stance='UNRESOLVED',new_stance='UNRESOLVED',
                evidence_ids=[],reason='fixture') for c in CLAIMS] if phase=='revise' else [])

    result=run(pair,tmp_path/'debate',model,day='2026-11-17',max_rounds=1,
               a_evidence=[crosscheck],c_evidence=[prediction,coverage,rejected])
    assert read_seal(tmp_path/'debate/c-evidence.json')['payload']==[prediction,coverage,rejected]
    assert result['adjudication']['prediction_assessment']==[supported]
    assert result['automatic_trading'] is False and result['research_signal']=='WAIT'
    body=message('2026-11-17','12:30',pair,review,result)
    summary,details=body.split(DETAIL_BREAK)
    assert 'Polymarket｜价格预判已锁定 · ' in summary and '倾向成立 93.0%' in summary
    assert '事件影响｜SMH 信号分化' in details and '仅赔率' not in body
    assert 'Agent C｜政治政策｜本轮无符合条件的合约' in details
    assert '宏观经济｜CPI · 已查 2 个合约 · 盘口深度不足／价差过宽' in details
    table=next(block for block in review_blocks(body) if block['type']=='table')
    assert table['cells'][-1][0]['text']=='Polymarket'
    assert '倾向成立 93.0%' in table['cells'][-1][1]['text']


def test_normal_integration_admits_source_and_preflight_does_not_fetch(tmp_path,monkeypatch):
    import integration

    pair=dict(data_cutoff=FIRST.isoformat(),a={'date':'2026-11-16'},b={'date':'2026-11-16'})
    record={'id':'expectation:C:fixture','facts':locked()}
    monkeypatch.setattr(integration.time,'time',lambda:FIRST.timestamp())
    for name in ('supplement','macro_records','holdings_focus','merge_focus','moomoo_evidence','issuer_rows'):
        monkeypatch.setattr(integration,name,lambda *args,**kwargs:[])
    monkeypatch.setattr(integration,'collect_news',lambda *args:([],{}))
    monkeypatch.setattr(integration,'collect_breaking_news',lambda *args:([],{}))
    monkeypatch.setattr(integration,'CodexResearch',lambda *args,**kwargs:None)
    monkeypatch.setattr(integration,'CachedEvidenceClient',lambda *args,**kwargs:None)
    monkeypatch.setattr(integration,'run',lambda *args,**kwargs:kwargs['c_evidence'])
    with patch.object(integration,'prediction_agent',return_value=[record]) as collect:
        assert integration.execute(pair,tmp_path,'2026-11-17','10:05')==[record]
        assert integration.execute(pair,tmp_path,'2026-11-17','10:05',preflight=True)==[]
        collect.assert_called_once_with(tmp_path,'2026-11-17','10:05',deadline=FIRST.timestamp()+270)

def test_early_prediction_evidence_is_reused_without_second_fetch(tmp_path,monkeypatch):
    import integration
    pair=dict(data_cutoff=FIRST.isoformat(),a={'date':'2026-11-16'},b={'date':'2026-11-16'})
    record={'id':'expectation:C:fixture','facts':locked()}
    monkeypatch.setattr(integration.time,'time',lambda:FIRST.timestamp()+142)
    for name in ('supplement','macro_records','holdings_focus','merge_focus','moomoo_evidence','issuer_rows'):
        monkeypatch.setattr(integration,name,lambda *args,**kwargs:[])
    monkeypatch.setattr(integration,'collect_news',lambda *args:([],{}))
    monkeypatch.setattr(integration,'collect_breaking_news',lambda *args:([],{}))
    monkeypatch.setattr(integration,'CodexResearch',lambda *args,**kwargs:None)
    monkeypatch.setattr(integration,'CachedEvidenceClient',lambda *args,**kwargs:None)
    monkeypatch.setattr(integration,'run',lambda *args,**kwargs:kwargs['c_evidence'])
    with patch.object(integration,'prediction_agent') as collect:
        assert integration.execute(pair,tmp_path,'2026-11-17','10:05',early_predictions=[record])==[record]
        assert integration.execute(pair,tmp_path,'2026-11-17','10:05',early_predictions=[])==[]
        collect.assert_not_called()
