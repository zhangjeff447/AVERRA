from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from anchor_broker import AnchorReadTransport, adjacent_portfolio, cash_components, position_map, verify_quote
from etf.funds import PortfolioValuationMismatch


class StubTransport:
    def __init__(self):
        self.calls = []

    def call_tool(self, name, params):
        self.calls.append((name, params))
        return {'data': {}}


def test_native_read_boundary_accepts_noncore_symbols_and_denies_order_tools():
    remote = StubTransport()
    transport = AnchorReadTransport(remote)
    transport.call_tool('get_equity_quotes', {'symbols': ['CRWD', 'VOO', 'SMH']})
    for name in ('review_equity_order', 'place_equity_order', 'cancel_equity_order'):
        with pytest.raises(PermissionError, match='anchor_read_only'):
            transport.call_tool(name, {'symbol': 'CRWD'})
    assert remote.calls == [('get_equity_quotes', {'symbols': ['CRWD', 'VOO', 'SMH']})]


def test_noncore_positions_are_reconciled_and_duplicate_rejected():
    row = dict(symbol='CRWD', quantity='.07', shares_available_for_sells='.05')
    assert position_map([row]) == {'CRWD': {'quantity': '0.07', 'sellable': '0.05'}}
    with pytest.raises(ValueError, match='duplicate'):
        position_map([row, row])
    with pytest.raises(ValueError, match='sellable_exceeds'):
        position_map([dict(row, shares_available_for_sells='1')])


@pytest.fixture
def funds():
    portfolio = dict.fromkeys(('options_value', 'futures_value', 'event_contracts_value', 'crypto_value',
                               'mutual_funds_value', 'fixed_income_value'), '0')
    portfolio.update(currency='USD', cash='86.63', pending_deposits='0',
                     buying_power={'buying_power': '500', 'unleveraged_buying_power': '86.63'})
    return dict(agentic_allowed=True, type='limited_margin', unsettled_funds='2.00'), portfolio


def test_spend_ceiling_excludes_unsettled_and_never_uses_leveraged_power(funds):
    account, portfolio = funds
    assert cash_components(account, portfolio)['safe_settled_cash'] == Decimal('84.38')
    portfolio['buying_power']['unleveraged_buying_power'] = '40.00'
    assert cash_components(account, portfolio)['safe_settled_cash'] == Decimal('39.75')


@pytest.mark.parametrize('field,value,error', [
    ('margin_used', '0.01', 'margin_in_use'),
    ('pending_deposits', '86.38', 'pending_external_credit_wait'),
    ('options_value', '1.00', 'account_has_unsupported_assets'),
])
def test_unverified_buying_funds_fail_closed(funds, field, value, error):
    account, portfolio = funds
    portfolio[field] = value
    with pytest.raises(ValueError, match=error):
        cash_components(account, portfolio)


def test_parse_quote_checks_freshness_and_spread():
    now = datetime.now(timezone.utc)
    quote = dict(source='broker_mcp', is_realtime=True, is_stale=False,
                 timestamp=now.isoformat(), bid='99.99', ask='100.01', last='100')
    verify_quote(quote, now)
    with pytest.raises(ValueError, match='stale_or_future'):
        verify_quote(quote, now + timedelta(seconds=61))
    with pytest.raises(ValueError, match='spread'):
        verify_quote(dict(quote, ask='105'), now)


def test_valuation_reread_reconciles_only_with_unchanged_funds(funds):
    account, before = funds
    before['total_value'] = '588.01'
    aligned = dict(before, total_value='586.62')
    assert adjacent_portfolio(account,before,Decimal('500'),lambda:aligned)[0] == aligned
    for after in (dict(aligned,cash='86.62'),dict(aligned,total_value='586.89'),
                  dict(aligned,external_cash_events=[{'kind':'DEPOSIT'}])):
        with pytest.raises(PortfolioValuationMismatch):
            adjacent_portfolio(account,before,Decimal('500'),lambda:after)
