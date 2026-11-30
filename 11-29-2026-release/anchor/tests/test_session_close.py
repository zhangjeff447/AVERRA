from datetime import datetime
from decimal import Decimal

from session_close import completed_session
from test_native_order import BrokerFixture


def test_close_records_quant_cash_without_duplicate_sweep_or_false_drawdown(tmp_path):
    broker = BrokerFixture()
    at = datetime.fromisoformat('2026-12-04T16:05:00-05:00')
    broker.snapshot.update(as_of=at.isoformat(),external_cash_events=[
        dict(id='deposit-1',kind='DEPOSIT',received_at='2026-12-04T10:00:00-05:00',
             net_amount='900',source='broker',status='completed')])
    broker.snapshot['funds'].update(cash='986.63',safe_settled_cash='986.38')
    opening = dict(account_hash=broker.expected_account_hash,opening_snapshot=dict(
        asof='2026-11-30T10:00:00-05:00',books={'CORE':{'cash_cents':25,'positions':{}},
                                               'QUANT':{'cash_cents':8638,'positions':{}}}))
    previous = dict(valued_through='2026-12-03',prior_nav_cents=8638,unit='1',cycle_peak='1',paused=False,stage='1',
                    cash_cutoff='2026-12-03T16:05:00-05:00')
    daily = dict(known_through='2026-12-03',regimes_by_close={'2026-12-03':'STRONG_BULL'},regime='STRONG_BULL')
    args = (tmp_path/'journal.sqlite',tmp_path/'risk.sqlite',broker,opening,daily,previous,{},at)
    first = completed_session(*args)
    assert completed_session(*args) == first
    assert first['nav_cents'] == 55229 and Decimal(first['unit']) == 1
