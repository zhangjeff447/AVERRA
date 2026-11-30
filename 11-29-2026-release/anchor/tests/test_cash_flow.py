from datetime import datetime
from decimal import Decimal

import pytest

from cash_flow import allocate_cash_events

START = datetime.fromisoformat('2026-11-23T13:05:00-05:00')
NOW = datetime.fromisoformat('2026-12-03T13:00:00-05:00')


def entry(identifier, amount, *, day='2026-12-01', kind='DEPOSIT', symbol=None):
    return dict(id=identifier, net_amount=amount, received_at=day+'T10:00:00-05:00',
                kind=kind, symbol=symbol, source='broker', status='completed')


def test_post_opening_deposits_and_dividends_keep_identified_sleeves():
    first = entry('a','300')
    events = [entry('base','86.38',day='2026-11-23'), first, first, entry('b','100'),
              entry('c','3',kind='DIVIDEND',symbol='SMH'), entry('d','5',kind='DIVIDEND',symbol='CRWD')]
    credits = allocate_cash_events(events,since=START,now=NOW,regimes={'2026-11-30':'STRONG_BULL'},quant_symbols={'CRWD'})
    assert sum(c[1] for c in credits) == Decimal(353)
    assert sum(c[2] for c in credits) == Decimal(55)


def test_receipt_conflict_or_unclear_dividend_cannot_be_credited():
    with pytest.raises(ValueError, match='conflicting_cash_event'):
        allocate_cash_events([entry('a','100'),entry('a','101')],since=START,now=NOW,regimes={},quant_symbols=set())
    with pytest.raises(ValueError, match='dividend_sleeve_unknown'):
        allocate_cash_events([entry('a','100',kind='DIVIDEND',symbol='OTHER')],since=START,now=NOW,
                             regimes={},quant_symbols=set())
