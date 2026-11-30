from datetime import datetime, timedelta
import json
from pathlib import Path
from urllib.parse import urlsplit

from debate import CLAIMS, run, validated_cross_market
from etf.calendar import ET
from ledger import read_seal
from reporting import DETAIL_BREAK, message
from research import cross_market


DAY = '2026-11-11'
NOW = datetime(2026,11,11,10,5,tzinfo=ET)
ROOT = Path(__file__).resolve().parents[1]


def fixture(url):
    symbol = urlsplit(url).path.rsplit('/',1)[-1]
    instrument_type = {'DX-Y.NYB':'INDEX','CL=F':'FUTURE'}.get(symbol,'ETF')
    sessions = (2,3,4,5,6,9,10,11)
    closes = [value*(6 if symbol=='VOO' else 1) for value in (90,100,101,102,103,104,105,999)]
    chart = dict(meta=dict(symbol=symbol,instrumentType=instrument_type,currency='USD',
                           exchangeTimezoneName='America/New_York',dataGranularity='1d'),
                 timestamp=[int(datetime(2026,11,day,9,30,tzinfo=ET).timestamp()) for day in sessions],
                 indicators=dict(quote=[dict(close=closes)]))
    return json.dumps(dict(chart=dict(result=[chart]))).encode()


def test_cross_market_uses_completed_matching_sessions_and_archived_cutoff(tmp_path):
    rows=cross_market.records(tmp_path,DAY,NOW,fetch_missing=True,getter=fixture,clock=lambda:NOW)
    assert [r['id'] for r in rows]==['cross:B:DXY','cross:B:GLD','cross:B:VOO','cross:B:WTI']
    assert [r['facts']['close'] for r in rows]==[105,105,630,105]
    assert all(r['as_of']=='2026-11-10' and r['facts']['change_5d_pct']==5 for r in rows)
    assert cross_market.records(tmp_path,DAY,NOW-timedelta(seconds=1))==[]
    assert cross_market.records(tmp_path,DAY,NOW)==rows


def test_cross_market_enters_b_first_and_requires_independent_confirmation(tmp_path):
    rows=cross_market.records(tmp_path,DAY,NOW,fetch_missing=True,getter=fixture,clock=lambda:NOW)
    treasury=dict(id='macro:B:FRED:DGS10',role='B',scope=['QQQ','SMH'],kind='macro_observations',
                  origin_id='treasury',as_of='2026-11-10',
                  facts=dict(field='dgs10',observed_on='2026-11-10',value=4.1))
    folder=ROOT/'engine/state/analysis/2026-11-09/15-30'
    pair=json.loads((folder/'sealed-pair.json').read_text())
    review=json.loads((folder/'conclusion-review.json').read_text())
    yes=dict(symbol='QQQ',view='MIXED',reason='原油与美债信号分化',evidence_ids=[rows[-1]['id'],treasury['id']])
    no=dict(symbol='SMH',view='RISK_UP',reason='只引用原油',evidence_ids=[rows[-1]['id']])
    voo=dict(symbol='VOO',view='MIXED',reason='大盘走强，美债仍需留意',
             evidence_ids=['cross:B:VOO',treasury['id']])

    def model(role,phase,context,schema,deadline):
        ids={r['id'] for r in context['evidence']}
        if role=='JUDGE':
            assert 'cross_market_assessment' in schema['required']
            assert 'contract roll' in context['cross_market_guidance']
            for assessment,symbols in (('cross_market_assessment',['QQQ','SMH','VOO']),('holdings_assessment',['QQQ','SMH'])):
                assert schema['properties'][assessment]['items']['properties']['symbol']['enum']==symbols
            current={r['id']:r for r in context['evidence']}
            assert 'VOO' in current[treasury['id']]['scope']
            return dict(findings=[dict(claim_id=c,verdict='UNRESOLVED',favored_role='NEITHER',
                evidence_ids=[],reason='fixture',remaining_uncertainty='fixture') for c in CLAIMS],
                summary='fixture',cross_market_assessment=[yes,no,voo])
        assert all((row['id'] in ids)==(role=='B' or phase=='revise') for row in rows)
        return dict(role=role,phase=phase,claims=[dict(id=c,stance='UNRESOLVED',
            evidence_ids=[],reason='fixture') for c in CLAIMS],requests=[],summary='fixture',
            revisions=[dict(claim_id=c,previous_stance='UNRESOLVED',new_stance='UNRESOLVED',
                evidence_ids=[],reason='fixture') for c in CLAIMS] if phase=='revise' else [])

    result=run(pair,tmp_path/'debate',model,day=DAY,max_rounds=1,b_evidence=[*rows,treasury])
    assert read_seal(tmp_path/'debate/b-evidence.json')['payload']==[*rows,treasury]
    assert result['adjudication']['cross_market_assessment']==[yes,voo]
    summary,_,details=message(DAY,'10:05',pair,review,result).partition(DETAIL_BREAK)
    assert '跨市场' not in summary
    assert 'VOO｜11-10 收盘 $630.00 · 5日 +5.00% · 大盘走强，美债仍需留意' in summary
    assert '美元 DXY 105.00' in details and '黄金代理 GLD $105.00' in details
    assert '标普500 VOO $630.00' in details
    assert 'WTI 原油期货 $105.00/桶' in details
    assert '跨市场复核｜QQQ 信号分化' in details


def test_voo_requires_own_price_and_a_recent_independent_macro_record():
    market=dict(id='cross:B:VOO',kind=cross_market.KIND,scope=['VOO'],origin_id='quote',
                available_at=NOW.isoformat())
    macro=dict(id='macro:B:FRED:DGS10',kind='macro_observations',scope=['VOO'],origin_id='fred',
               as_of='2026-11-10')
    evidence={r['id']:r for r in (market,macro)}
    row=dict(symbol='VOO',view='MIXED',reason='test',evidence_ids=list(evidence))
    assert validated_cross_market([row],evidence)==[row]
    assert not validated_cross_market([dict(row,evidence_ids=[macro['id']])],evidence)
    assert not validated_cross_market([dict(row,evidence_ids=[market['id']])],evidence)
    assert not validated_cross_market([row],dict(evidence,**{macro['id']:dict(macro,as_of='2026-10-01')}))
