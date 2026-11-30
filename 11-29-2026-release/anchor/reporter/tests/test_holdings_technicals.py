from datetime import datetime
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/'research'),str(ROOT/'engine/frozen')]
from etf.calendar import ET, exchange
from research.holdings_technicals import (
    EVIDENCE_ID, PERIODS, collect, completed_bars, daily_bars, indicators, universe,
)
from debate import CLAIMS, run
from sources import EvidenceClient
from ledger import read_seal


def holdings(fund):
    return dict(as_of='2026-11-05',source_url='https://example.com/'+fund,raw_sha256='a'*64,
        source_positions=[dict(symbol=s,name='Shared Issuer' if s=='SAME' else s,weight=.1,equity=True)
                          for s in ['SAME',*(fund+str(i) for i in range(9))]])


def chart(ticker, dates):
    prices = [100.+i/10 for i in range(len(dates))]
    return {'chart':{'result':[dict(meta=dict(symbol=ticker,currency='USD',instrumentType='EQUITY'),
        timestamp=[int(datetime.fromisoformat(day+'T12:00:00').replace(tzinfo=ET).timestamp()) for day in dates],
        indicators={'quote':[dict(open=prices,close=prices,high=[p+1 for p in prices],
                                  low=[p-1 for p in prices],volume=[1000]*len(prices))]})]}}


def test_calendar_completion_holidays_and_stale_prices():
    dates = list(exchange().sessions_in_range('2026-06-29','2026-07-08').strftime('%Y-%m-%d'))
    result = daily_bars(chart('SAME',dates),'SAME','2026-07-08','2026-06-29')
    assert [row[0] for row in completed_bars(result,'weekly')] == ['2026-07-02']
    assert not completed_bars(result,'monthly')
    assert all(row[-1]==5000 for row in completed_bars(result,'five_sessions'))
    with pytest.raises(ValueError,match='MISSING_OR_STALE_SESSION'):
        daily_bars(chart('SAME',dates[:-1]),'SAME','2026-07-08','2026-06-29')
    with pytest.raises(ValueError,match='MISSING_OR_STALE_SESSION'):
        daily_bars(chart('SAME',dates[:2]+dates[3:]),'SAME','2026-07-08','2026-06-29')


def test_weighted_dedupe_including_share_classes():
    qqq, smh = holdings('QQQ'), holdings('SMH')
    qqq['source_positions'][0]['weight'] = .07
    qqq['source_positions'].append(dict(symbol='SAMEC',name='Shared Issuer',weight=.03,equity=True))
    funds, companies = universe(dict(QQQ=qqq,SMH=smh))
    shared = next(c for c in companies if c['ticker']=='SAME')
    assert len(companies)==19 and shared['symbols']==['SAME','SAMEC']
    assert shared['weights_pct']==dict(QQQ=10.,SMH=10.)
    assert funds['QQQ']['top_weight_pct']==100.


def test_calculation_coverage_and_no_duplicate_fetch(tmp_path):
    reference = '2026-11-06'
    dates = list(exchange().sessions_in_range('2020-11-09','2026-11-09').strftime('%Y-%m-%d'))
    calls = []
    def getter(url):
        ticker=urlsplit(url).path.rsplit('/',1)[-1]
        calls.append(ticker)
        return json.dumps(chart(ticker,dates)).encode()
    snapshots = {f:holdings(f) for f in ('QQQ','SMH')}
    record = collect(snapshots,tmp_path,reference,fetch_missing=True,getter=getter)
    shared = next(c for c in record['facts']['companies'] if c['ticker']=='SAME')
    assert len(calls)==19 and calls.count('SAME')==1
    assert all(p in shared['periods'] for p in PERIODS)
    assert shared['periods']['daily']['end']==reference
    assert shared['periods']['monthly']['end']=='2026-10-30'
    assert shared['periods']['daily']['rsi14']==100.
    assert shared['periods']['daily']['relative_volume20']==1.
    assert indicators([]) is None
    cached = collect(snapshots,tmp_path,reference,fetch_missing=False,
                     getter=lambda _:pytest.fail('unexpected network fetch'))
    assert cached['facts']==record['facts']


def test_both_initial_contexts_receive_one_shared_seal(tmp_path):
    pair_path = ROOT/'engine/state/analysis/2026-10-27/10-05/sealed-pair.json'
    pair = json.loads(pair_path.read_text())
    record = collect({'QQQ':holdings('QQQ')},tmp_path/'prices','2026-11-06',fetch_missing=False)
    contexts = {}
    class Model:
        def __call__(self,role,phase,context,*args):
            contexts[role]=context
            if role=='JUDGE':
                return dict(findings=[dict(claim_id=c,verdict='UNRESOLVED',favored_role='NEITHER',
                    evidence_ids=[],reason='fixture',remaining_uncertainty='fixture') for c in CLAIMS],
                    holdings_assessment=[dict(symbol='QQQ',view='INSUFFICIENT',reason='fixture',
                        evidence_ids=[EVIDENCE_ID])],summary='fixture')
            return dict(role=role,phase=phase,claims=[dict(id=c,stance='UNRESOLVED',evidence_ids=[],
                reason='fixture') for c in CLAIMS],requests=[],revisions=[],summary='fixture')
    result = run(pair,tmp_path/'debate',Model(),day='2026-10-27',max_rounds=0,
        client=EvidenceClient('2026-10-27',tmp_path/'sources'),shared_evidence=[record])
    for role in ('A','B','JUDGE'):
        assert sum(e['id']==EVIDENCE_ID for e in contexts[role]['evidence'])==1
    assert all(e['role'] in ('A','SHARED') for e in contexts['A']['evidence'])
    assert all(e['role'] in ('B','SHARED') for e in contexts['B']['evidence'])
    assert read_seal(tmp_path/'debate/shared-evidence.json')['payload']==[record]
    assert result['adjudication']['holdings_assessment'][0]['evidence_ids']==[EVIDENCE_ID]
