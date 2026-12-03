from core_schedule import source_capacity
from sale_credit import booked_order_cap, broker_order_cap, sale_credit_proof


def portfolio(cash, buying_power, settled, unsettled='0'):
    return {'funds': {'cash': cash, 'unleveraged': buying_power,
                      'safe_settled_cash': settled, 'unsettled': unsettled}}


def test_buying_power_can_fund_existing_core_balance_instantly():
    books = {'cash_cents': {'CORE': 5025, 'QUANT': 3500}, 'unallocated_cash_cents': 1500}
    broker = portfolio('100.25', '100.25', '10.00')
    assert broker_order_cap(broker) == 10000
    assert booked_order_cap(books, broker) == 8500
    assert source_capacity(books, broker, 'WEEKLY') == 5000


def test_unallocated_power_does_not_increase_core_balance():
    books = {'cash_cents': {'CORE': 50, 'QUANT': 20}, 'unallocated_cash_cents': 12430}
    broker = portfolio('125.00', '125.00', '14.75', '110.00')
    assert booked_order_cap(books, broker) == 45
    assert source_capacity(books, broker, 'WEEKLY') == 25


def test_unleveraged_power_is_the_order_cap_and_t0_cannot_reuse_booked_cash():
    broker = portfolio('100.25', '80.25', '10', '90')
    day = '2026-12-03'
    sale = dict(fill_id='sale', book='QUANT', status='FILLED_UNSETTLED', session=day,
                net_cents=8000, remaining_cents=8000, spent_cents=0)
    books = {'cash_cents': {'CORE': 7000, 'QUANT': 1000}, 'same_day_quant_sales': [sale]}
    assert broker_order_cap(broker) == 8000
    assert sale_credit_proof(books, broker, 'STRONG_BULL', day)['broker_credit'] == '0.25'
    assert broker_order_cap(portfolio('30.25', '80.25', '5')) == 8000
