from datetime import date,datetime,timezone
import json
from pathlib import Path
import pytest

from reporting import available_components
from research.macro_gap import parse
from valuation_refresh import yahoo_completed_closes

ROOT = Path(__file__).resolve().parents[1]


def test_cpi_uses_same_month_when_a_month_is_missing():
    raw = b'observation_date,CPIAUCSL\n2025-08-01,99\n2025-09-01,100\n2025-10-01,\n2026-09-01,104\n2026-10-01,105\n'
    assert parse(raw,'CPIAUCSL','2026-09-30')['value']==4
    with pytest.raises(KeyError):
        parse(raw,'CPIAUCSL','2026-11-09')
    with pytest.raises(ValueError,match='stale'):
        parse(b'observation_date,DFF\n2026-09-01,3.75\n','DFF','2026-11-09')


def test_verified_partial_values_visible_without_relabelling_official_valuation():
    folder = ROOT/'engine/state/analysis/2026-11-09/12-30'
    pair = json.loads((folder/'sealed-pair.json').read_text())
    sections = json.loads((folder/'conclusion-review.json').read_text())['report']['components']
    sample = dict(id='derived:B:SMH',kind='b_report_only_derived',as_of='2026-11-04',scope=['SMH'],
                  facts=dict(covered_price_to_sales=dict(value=10.8878,nav_coverage_pct=78.99),
                             inventory_proxy=dict(value_pct=17.83,issuers=17,nav_coverage_pct=73.08)))
    macro = dict(id='macro:B:FRED:DFF',kind='macro_observations',
                 facts=dict(field='fed_funds',value=3.88,observed_on='2026-11-05'))
    quote = dict(id='derived:B:moomoo:SMH',kind='b_report_only_derived',scope=['SMH'],facts={'close_usd':463.96})
    effective,lines=available_components(pair,sections,{'supplemental_facts':[sample,quote,macro]})
    assert effective['macro']['observations']['fed_funds']==3.88
    assert sections['macro']['observations']['fed_funds'] is None
    assert 'forward_pe' in effective['valuations']['SMH']['missing']
    assert any('市销率 10.89×（覆盖 79.0%）' in line for line in lines)
    assert any('成分库存天数同比 +17.83%' in line for line in lines)


def test_yahoo_requires_completed_matching_etf_quote():
    day = date(2026,11,6)
    finished = datetime(2026,11,6,21,0,tzinfo=timezone.utc)
    chart=dict(meta=dict(symbol='QQQ',currency='USD',instrumentType='ETF',
                         regularMarketTime=finished.timestamp()),timestamp=[finished.timestamp()],
               indicators=dict(quote=[dict(close=[656.1],high=[660],low=[650],volume=[1000])]))
    payload=dict(chart=dict(result=[chart]))
    assert yahoo_completed_closes(payload,'QQQ',{day},finished)[day]==656.1
    with pytest.raises(ValueError,match='finality'):
        yahoo_completed_closes(payload,'QQQ',{day},finished.replace(hour=20))
    with pytest.raises(ValueError,match='finality'):
        yahoo_completed_closes(payload,'SMH',{day},finished)
