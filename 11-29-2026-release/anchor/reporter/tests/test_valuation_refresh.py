from datetime import date,datetime,timedelta
import gzip
import json
from pathlib import Path

import pytest
import service  # Loads the package's own exchange calendar.
from valuation_model import compute,holdings,us_metrics,close_prices
from valuation_refresh import due_session,tick

ROOT = Path(__file__).resolve()
PROJECT = next(p for p in ROOT.parents if (p/'production').is_dir())


def test_replay_same_prices_and_original_cashflow_result():
    folder = PROJECT/'work/etf-constituent-valuation-20261105'
    def read(name):
        return json.loads((folder/name).read_text())
    day,groups=holdings(read('qqq-holdings.json'),read('smh-holdings.json'))
    ciks={row['ticker']:row['cik_str'] for row in read('sec-tickers.json').values()}
    reports=read('valuation-scenarios.json')
    market=date(2026,11,5)
    facts={}
    for symbol in {name for group in groups.values() for name,_,_ in group}:
        path=folder/'edgar'/f'{ciks.get(symbol)}.json.gz'
        if path.exists():
            with gzip.open(path,'rt') as f:
                tags=json.load(f)['facts'].get('us-gaap',{})
            facts[symbol]=us_metrics(tags,symbol,day)
    closes={s:{day:row['close_1104'],market:row['close_1105']} for s,row in reports.items()}
    snapshot,_=compute(groups,facts,closes,day,market,observed_day=market)
    for symbol,row in snapshot['symbols'].items():
        assert row['center']==round(reports[symbol]['estimated_cashflow_value'][1])
        assert row['base_cashflow_per_share']==pytest.approx(reports[symbol]['fcf_proxy_per_fund_share'])
    with pytest.raises(ValueError,match='cashflow_coverage'):
        compute(groups,{},closes,day,market,observed_day=market)


def test_refresh_runs_after_close_and_preserves_last_good_on_failure(tmp_path):
    current=tmp_path/'data/valuation-telegram.json'
    current.parent.mkdir()
    current.write_text('{"market_as_of":"2026-11-04"}')
    received=[]
    def fail(root,day):
        received.append(day)
        raise ValueError('holdings_dates_unaligned')
    at=datetime.fromisoformat('2026-11-05T17:30:00-05:00')
    assert tick(tmp_path,at-timedelta(minutes=1),update=fail) is None
    assert tick(tmp_path,at,update=fail)['status']=='VALUATION_DEFERRED'
    assert tick(tmp_path,at+timedelta(minutes=1),update=fail)['status']=='VALUATION_RETRY_DEFERRED'
    assert received==[date(2026,11,5)] and current.read_text()=='{"market_as_of":"2026-11-04"}'
    assert due_session(datetime.fromisoformat('2026-11-27T14:29:59-05:00')) is None
    assert due_session(datetime.fromisoformat('2026-11-27T14:30:00-05:00'))==date(2026,11,27)
    assert due_session(datetime.fromisoformat('2026-11-07T17:30:00-05:00')) is None


def test_incomplete_close_cannot_be_used():
    market=date(2026,11,5)
    raw={'status':{'rCode':200},'data':{'symbol':'QQQ','tradesTable':{'rows':[
        {'date':'11/04/2026','close':'691.95','high':'701','low':'689','volume':'40,000'}
    ]}}}
    with pytest.raises(ValueError,match='missing_completed_close'):
        close_prices(raw,'QQQ',{market})
