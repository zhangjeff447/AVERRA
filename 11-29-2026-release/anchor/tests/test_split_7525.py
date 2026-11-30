from decimal import Decimal

from cash_flow import allocate_cash_events
from test_cash_flow import START, NOW, entry


def test_irregular_deposits_and_duplicates():
    first = entry('a', '100')
    events = [first, first, entry('b', '150'), entry('c', '100')]
    rows = allocate_cash_events(events, since=START, now=NOW, regimes={'2026-11-30':'DEFENSIVE'}, quant_symbols=set())
    assert [(x[1], x[2]) for x in rows] == [(Decimal('100'), Decimal('0')), (Decimal('150'), Decimal('0')), (Decimal('50'), Decimal('50'))]


def test_threshold_resets_per_calendar_month():
    rows = allocate_cash_events([entry('nov', '400', day='2026-11-24'), entry('dec', '25')],
                                since=START, now=NOW, regimes={'2026-11-23':'DEFENSIVE','2026-11-30':'DEFENSIVE'}, quant_symbols=set())
    assert [(x[1], x[2]) for x in rows] == [(Decimal('300'), Decimal('100')), (Decimal('25'), Decimal('0'))]


def test_bull_restores_original_350_core_threshold():
    rows = allocate_cash_events([entry('bull','400')], since=START, now=NOW,
                                regimes={'2026-11-30':'STRONG_BULL'}, quant_symbols=set())
    assert [(x[1], x[2]) for x in rows] == [(Decimal('350'), Decimal('50'))]
