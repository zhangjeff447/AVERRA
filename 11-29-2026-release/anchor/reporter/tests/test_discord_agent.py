"""Offline source/date gates, report-only E witness and unchanged model-call budget."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest
from research.discord_agent import CHANNEL, USERNAME, LABEL, ingest, collect, report
from debate import run, adjudicate, witness_answer, validate_agent
from ledger import read_seal, source_groups
from reporting import message, DETAIL_BREAK
from sender import review_blocks
from test_abcd_debate import fixture_pair, scripted, Client

NOW=datetime.fromisoformat('2026-11-20T09:00:00-05:00')


def capture():
    return dict(channel_url=CHANNEL,username=USERNAME,display_name='community_member',method='VISIBLE_UI_CAPTURE',
        report_timezone='America/Los_Angeles',report_day='2026-11-18',
        posted_at='2026-11-19T11:21:00-05:00',captured_at=NOW.isoformat(),coverage_note='仅市场摘录；不是原发言全量记录。',
        items=[dict(symbol='AMZN',speaker='给瘸子代言的叔',opinion='看好至300美元，属于个人目标',
            excerpt='AMZN：认为 $300 应该快了。（来自于「给瘸子代言的叔」）',price_text='$300',scope=['VOO','QQQ','SMH','TQQQ'])])


def test_idempotent_capture_and_dated_opinion(tmp_path):
    p=ingest(tmp_path,capture(),now=NOW)
    assert ingest(tmp_path,capture(),now=NOW)==p
    assert len(list(p.parent.glob('*.json')))==1
    rows,view=collect(tmp_path,NOW)
    assert view['status']=='READY' and rows[0]['role']=='E'
    assert rows[0]['facts']['use']=='SECONDARY_OPINION_ONLY_UNVERIFIED'
    summary,details=report(view)
    assert '11-19发布／11-18报告' in summary and '社区转述' in summary
    assert any('原文价格 $300' in d for d in details)
    assert any('不是实时报价' in d for d in details)


@pytest.mark.parametrize('field,value',[
    ('username','other'),('channel_url','https://discord.com/channels/other'),('method','PERSONAL_TOKEN'),
    ('captured_at','2026-11-20T10:00:00-05:00'),('posted_at','2026-11-20T10:00:00-05:00'),
    ('report_day','2026-11-21'),('posted_at','2026-11-19T11:21:00')])
def test_wrong_source_or_future_rejected(tmp_path,field,value):
    p=capture();p[field]=value
    with pytest.raises(ValueError):ingest(tmp_path,p,now=NOW)
    assert not list(tmp_path.rglob('*.json'))


def test_no_fabricated_price_or_ambiguous_ticker(tmp_path):
    p=capture();p['items'][0]['price_text']='$999'
    with pytest.raises(ValueError):ingest(tmp_path,p,now=NOW)
    p=capture();p['items'][0]['symbol']='女大?'
    with pytest.raises(ValueError):ingest(tmp_path,p,now=NOW)


def test_unavailable_stale_tampered_and_historical_cutoff(tmp_path):
    assert collect(tmp_path,NOW)[1]['status']=='MISSING'
    path=ingest(tmp_path,capture(),now=NOW)
    assert collect(tmp_path,NOW-timedelta(minutes=1))[1]['status']=='MISSING'
    assert collect(tmp_path,NOW+timedelta(hours=9))[1]['status']=='STALE'
    payload=json.loads(path.read_text());payload['payload']['items'][0]['price_text']='$999'
    path.write_text(json.dumps(payload))
    assert collect(tmp_path,NOW)[1]['status']=='INVALID'


def test_empty_market_summary_and_latest_post_not_scrolling_back(tmp_path):
    p=capture();p['items']=[];ingest(tmp_path,p,now=NOW)
    assert '未见投资相关观点' in report(collect(tmp_path,NOW)[1])[0]
    q=capture();q['captured_at']=(NOW+timedelta(minutes=1)).isoformat();q['posted_at']='2026-11-18T11:14:00-05:00'
    q['report_day']='2026-11-17';ingest(tmp_path,q,now=NOW+timedelta(minutes=1))
    assert collect(tmp_path,NOW+timedelta(minutes=1))[1]['report_day']=='2026-11-18'


def test_prior_day_context_only_for_ab(tmp_path):
    p,review=fixture_pair();saved=deepcopy(p)
    ingest(tmp_path,capture(),now=NOW);rows,view=collect(tmp_path,NOW);contexts=[]
    def plan(role,phase,ids):
        assert rows[0]['id'] not in ids
        if phase=='initial':assert ('initial:B:SMH' in ids)==(role=='B')
        return {}, []
    result=run(p,tmp_path/'debate',scripted(contexts,plan),day='2026-11-19',max_rounds=1,
               client=Client(),e_evidence=rows,e_status=view)
    assert result['adjudication'] is not None and p==saved
    assert result['automatic_trading'] is False and result['requests']==0
    assert len(contexts)==5 # same A/B + revision + judge, zero extra E model calls
    for role, phase, context in contexts:
        # Community context decides what to verify in round 0 only; revisions stay short.
        assert ('community_reference' in context) == (role in ('A','B') and phase=='initial')
        assert 'AGENT_E' not in context.get('sources',{})
    assert read_seal(tmp_path/'debate/e-evidence.json')['payload']==rows
    assert result['e_evidence_ids']==[rows[0]['id']]
    assert not result['witness_answers']
    body=message('2026-11-19','15:30',p,review,result)
    blocks=review_blocks(body);table=next(b for b in blocks if b['type']=='table')
    assert not any(row[0]['text']=='Discord' for row in table['cells'])
    assert 'Agent E｜' not in body
    assert '原文价格 $300' not in body
    assert blocks[-1]['type']=='details'


def test_ab_cannot_request_e_as_witness(tmp_path):
    ingest(tmp_path,capture(),now=NOW);rows,_=collect(tmp_path,NOW)
    p,_=fixture_pair()
    request=dict(claim_id='SMH_DRAWDOWN_RISK_ELEVATED',question='q',source_id='AGENT_E')

    def plan(role,phase,ids):
        return {},[request] if role=='A' else []

    result=run(p,tmp_path/'gate',scripted([],plan),day='2026-11-19',max_rounds=1,client=Client(),e_evidence=rows)
    assert result['error_code']=='invalid_targeted_request'


@pytest.mark.parametrize('slot',['10:05','12:30','15:30'])
def test_daily_nine_capture_in_all_report_windows(tmp_path,slot):
    ingest(tmp_path,capture(),now=NOW)
    rows,view=collect(tmp_path,datetime.fromisoformat('2026-11-20T'+slot+':00-05:00'))
    assert rows and view['status']=='READY'


def test_daily_capture_does_not_roll_into_next_day(tmp_path):
    ingest(tmp_path,capture(),now=NOW)
    rows,view=collect(tmp_path,NOW+timedelta(days=1))
    assert not rows and view['status']=='MISSING'


def test_previous_day_is_et_calendar_date_including_dst(tmp_path):
    clock=datetime.fromisoformat('2026-11-02T09:00:00-05:00')
    body=capture();body.update(captured_at=clock.isoformat(),report_day='2026-10-31',posted_at='2026-11-02T04:30:00+00:00')
    ingest(tmp_path,body,now=clock)  # Nov 1 23:30 ET, although UTC date Nov 2
    assert collect(tmp_path,clock)[1]['status']=='READY'
    body['posted_at']='2026-11-02T05:30:00+00:00' # Nov 2 00:30 ET, excluded
    other=tmp_path/'same-day';ingest(other,body,now=clock)
    assert collect(other,clock)[1]['status']=='MISSING'


def test_summary_attributes_each_speaker():
    view = dict(capture(), status='READY')
    item = view['items'][0]
    view['items'] += [dict(item, symbol='VOO'), dict(item, speaker='暴富QQQ', symbol='QQQ'),
                      dict(item, speaker='老李子', symbol='SMH')]
    summary, _ = report(view)
    assert summary.count('大叔：') == 1
    assert 'Q姐：QQQ' in summary
    assert '老李子：SMH' in summary
