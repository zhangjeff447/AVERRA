"""The user's own trades in the shared account are attributed without stopping Anchor."""
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
import sqlite3

import pytest

from anchor_broker import adjacent_portfolio, cash_components
from anchor_cycle import reconciled_books
from manual_overlay import fold
from native_order import check_order
from session_close import completed_session
from test_native_order import BrokerFixture, NOW, case  # noqa: F401  (fixture)

LATER = (NOW + timedelta(minutes=5)).isoformat()


def opening_for(broker):
    return dict(account_hash=broker.expected_account_hash, opening_snapshot=dict(asof=NOW.isoformat(), books={
        'CORE': {'cash_cents': 25, 'positions': {}}, 'QUANT': {'cash_cents': 8638, 'positions': {}}}))


def equity(symbol, side, quantity, price, fill_id='e1', manual=False, at=LATER):
    """manual=False is the broker's flag for a user-placed order; None means the flag is missing."""
    return dict(symbol=symbol, side=side, state='filled', agent_initiated=manual,
                executions=[dict(id=fill_id, quantity=str(quantity), price=str(price), timestamp=at)])


def option(side, price, fill_id, at=LATER):
    return dict(chain_symbol='QQQ', agent_initiated=False, trade_value_multiplier='100', state='filled',
                legs=[dict(side=side, expiration_date='2026-11-25', strike_price='626', option_type='call',
                           executions=[dict(id=fill_id, quantity='1', price=str(price), timestamp=at)])])


@pytest.fixture
def world(tmp_path):
    broker = BrokerFixture()
    broker.snapshot['funds'].update(cash='86.63', safe_settled_cash='86.38')
    db = sqlite3.connect(tmp_path/'journal.sqlite')
    yield broker, opening_for(broker), db
    db.close()


def test_without_manual_activity_books_are_unchanged(world):
    broker, opening, db = world
    books = reconciled_books(db, opening, broker.snapshot, NOW, isolate_unattributed_increase=True)
    assert books['cash_cents'] == {'CORE': 25, 'QUANT': 8638}
    assert books['outside_cash_cents'] == 0 and books['outside_positions'] == {}
    assert books['manual_overlay'] is None and books['unallocated_cash_cents'] == 0


def test_manual_core_etf_buy_goes_to_core_and_quant_cash_is_untouched(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['orders'] = [equity('VOO', 'buy', '0.025', '600')]
    snap['positions'] = {'VOO': dict(quantity='0.025', sellable='0.025')}
    snap['funds'].update(cash='71.63', safe_settled_cash='71.38')
    books = reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)
    assert books['positions']['CORE'] == {'VOO': '0.025'}
    assert books['cash_cents'] == {'CORE': 0, 'QUANT': 8638}
    assert books['outside_cash_cents'] == -1475
    assert books['manual_overlay']['fill_ids'] == ['equity:e1']


def test_unflagged_trade_or_unexplained_gap_still_blocks(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['orders'] = [equity('VOO', 'buy', '0.025', '600', manual=None)]
    snap['positions'] = {'VOO': dict(quantity='0.025', sellable='0.025')}
    snap['funds'].update(cash='71.63')
    with pytest.raises(ValueError, match='sleeve_positions_unreconciled'):
        reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)
    # A share change without any manual fill (split, transfer) also blocks.
    snap['orders'] = []
    snap['funds'].update(cash='86.63')
    with pytest.raises(ValueError, match='sleeve_positions_unreconciled'):
        reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)


def test_cash_shortfall_without_evidence_or_beyond_manual_flow_blocks(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['funds'].update(cash='80.00')
    with pytest.raises(ValueError, match='cash_flow_requires_reconciliation'):
        reconciled_books(db, opening, snap, NOW, isolate_unattributed_increase=True)
    snap['orders'] = [equity('VOO', 'buy', '0.025', '600')]
    snap['positions'] = {'VOO': dict(quantity='0.025', sellable='0.025')}
    snap['funds'].update(cash='60.00')  # $15 buy explains only part of a $26.63 drop
    with pytest.raises(ValueError, match='cash_flow_requires_reconciliation'):
        reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)


def test_open_long_option_uses_core_then_outside_and_buys_stay_broker_capped(world, case):
    broker, opening, db = world
    snap = broker.snapshot
    snap['option_orders'] = [option('buy', '0.82', 'o1')]
    snap['funds'].update(cash='4.63', safe_settled_cash='4.38', outside_value='82')
    books = reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)
    assert books['cash_cents'] == {'CORE': 0, 'QUANT': 8638}
    assert books['outside_cash_cents'] == -8175
    _, decision = case
    decision['books'] = dict(books, as_of=NOW.isoformat())
    decision['order']['budget_cents'] = 400
    check_order(decision, snap, broker.expected_account_hash, NOW)
    decision['order']['budget_cents'] = 6000
    with pytest.raises(ValueError, match='insufficient_settled_sleeve_cash'):
        check_order(decision, snap, broker.expected_account_hash, NOW)


def test_option_round_trip_profit_is_isolated_then_folded_to_core_once(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['option_orders'] = [option('buy', '0.82', 'o1'), option('sell', '1.15', 'o2')]
    snap['orders'] = [equity('VOO', 'buy', '0.025', '600', 'e1'), equity('SMH', 'buy', '0.05', '300', 'e2')]
    snap['positions'] = {'VOO': dict(quantity='0.025', sellable='0.025'), 'SMH': dict(quantity='0.05', sellable='0.05')}
    snap['funds'].update(cash='89.63', safe_settled_cash='89.38')  # +33 option profit, -30 ETF buys
    at = NOW + timedelta(hours=6)
    books = reconciled_books(db, opening, snap, at, isolate_unattributed_increase=True)
    assert books['unallocated_cash_cents'] == 300 and books['manual_overlay']['explained_increase_cents'] == 300
    row = fold(db, '2026-11-23', at.isoformat(), books)
    assert row['cash_cents'] == {'CORE': 300} and row['positions'] == {'CORE': {'VOO': '0.025', 'SMH': '0.05'}}
    nxt = reconciled_books(db, opening, snap, at + timedelta(hours=18), isolate_unattributed_increase=True)
    assert nxt['cash_cents'] == {'CORE': 325, 'QUANT': 8638} and nxt['unallocated_cash_cents'] == 0
    assert nxt['positions']['CORE'] == {'VOO': '0.025', 'SMH': '0.05'} and nxt['manual_overlay'] is None
    assert fold(db, '2026-11-24', at.isoformat(), nxt) is None


def test_outside_debt_is_repaid_before_core_gets_later_profit(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['option_orders'] = [option('buy', '0.82', 'o1')]
    snap['funds'].update(cash='4.63', safe_settled_cash='4.38', outside_value='82')
    at = NOW + timedelta(hours=6)
    fold(db, '2026-11-23', at.isoformat(), reconciled_books(db, opening, snap, at, isolate_unattributed_increase=True))
    snap['option_orders'].append(option('sell', '1.15', 'o2', at=(at + timedelta(hours=18)).isoformat()))
    snap['funds'].update(cash='119.63', safe_settled_cash='119.38', outside_value='0')
    later = at + timedelta(hours=19)
    books = reconciled_books(db, opening, snap, later, isolate_unattributed_increase=True)
    assert books['unallocated_cash_cents'] == 11500 and books['outside_cash_cents'] == -8175
    assert fold(db, '2026-11-24', later.isoformat(), books)['cash_cents'] == {'OUTSIDE': 8175, 'CORE': 3325}
    final = reconciled_books(db, opening, snap, later + timedelta(hours=1), isolate_unattributed_increase=True)
    assert final['cash_cents'] == {'CORE': 3325, 'QUANT': 8638} and final['outside_cash_cents'] == 0


def test_manual_shares_of_a_quant_symbol_stay_outside_and_quant_sells_only_its_own(world, case):
    broker, opening, db = world
    snap = broker.snapshot
    snap['orders'] = [equity('CRWD', 'buy', '0.04', '250')]
    snap['positions'] = {'CRWD': dict(quantity='0.04', sellable='0.04')}
    snap['funds'].update(cash='76.63', safe_settled_cash='76.38')
    books = reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)
    assert books['outside_positions'] == {'CRWD': '0.04'} and books['positions']['QUANT'] == {}
    _, decision = case
    decision['books'] = dict(books, as_of=NOW.isoformat())
    decision['order'].update(side='SELL', quantity='0.04', basis_per_share='250')
    with pytest.raises(ValueError, match='not_enough_sellable_shares'):
        check_order(decision, snap, broker.expected_account_hash, NOW)
    # Selling shares the ledger gives to QUANT, beyond OUTSIDE, can never be attributed.
    snap['orders'].append(equity('CRWD', 'sell', '0.05', '250', 'e2'))
    snap['positions'] = {}
    with pytest.raises(ValueError, match='sleeve_positions_unreconciled'):
        reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)


def test_close_folds_manual_activity_and_quant_nav_is_unchanged(tmp_path):
    broker = BrokerFixture()
    at = datetime.fromisoformat('2026-12-04T16:05:00-05:00')
    fill_at = '2026-12-04T11:00:00-05:00'
    broker.snapshot.update(as_of=at.isoformat(), external_cash_events=[],
                           orders=[equity('VOO', 'buy', '0.025', '600', at=fill_at)],
                           option_orders=[option('buy', '0.82', 'o1', fill_at), option('sell', '1.15', 'o2', fill_at)],
                           positions={'VOO': dict(quantity='0.025', sellable='0.025')})
    broker.snapshot['funds'].update(cash='104.63', safe_settled_cash='104.38')
    opening = dict(account_hash=broker.expected_account_hash, opening_snapshot=dict(
        asof='2026-11-30T10:00:00-05:00', books={'CORE': {'cash_cents': 25, 'positions': {}},
                                                'QUANT': {'cash_cents': 8638, 'positions': {}}}))
    previous = dict(valued_through='2026-12-03', prior_nav_cents=8638, unit='1', cycle_peak='1', paused=False, stage='1',
                    cash_cutoff='2026-12-03T16:05:00-05:00')
    daily = dict(known_through='2026-12-03', regimes_by_close={'2026-12-03': 'STRONG_BULL'}, regime='STRONG_BULL')
    args = (tmp_path/'journal.sqlite', tmp_path/'risk.sqlite', broker, opening, daily, previous, {}, at)
    first = completed_session(*args)
    assert first['nav_cents'] == 8638 and Decimal(first['unit']) == 1
    assert completed_session(*args) == first
    with sqlite3.connect(tmp_path/'journal.sqlite') as db:
        rows = db.execute('SELECT session,cash_json,positions_json FROM anchor_manual_adjustments').fetchall()
        assert rows == [('2026-12-04', '{"CORE": 1800}', '{"CORE": {"VOO": "0.025"}}')]
        books = reconciled_books(db, opening, broker.snapshot, at + timedelta(days=1))
    assert books['cash_cents'] == {'CORE': 1825, 'QUANT': 8638} and books['unallocated_cash_cents'] == 0


def test_broker_allows_long_options_but_not_short(tmp_path):
    portfolio = dict.fromkeys(('options_value', 'futures_value', 'event_contracts_value', 'crypto_value',
                               'mutual_funds_value', 'fixed_income_value'), '0')
    portfolio.update(currency='USD', cash='4.63', pending_deposits='0', options_value='82.00',
                     buying_power={'buying_power': '4.63', 'unleveraged_buying_power': '4.63'})
    account = dict(agentic_allowed=True, type='limited_margin', unsettled_funds='0')
    funds = cash_components(account, portfolio)
    assert funds['outside_value'] == Decimal('82.00') and funds['safe_settled_cash'] == Decimal('4.38')
    portfolio['total_value'] = '186.63'
    assert adjacent_portfolio(account, portfolio, Decimal('100'), lambda: portfolio)[0] == portfolio
    portfolio['options_value'] = '-5'
    with pytest.raises(ValueError, match='account_has_short_options'):
        cash_components(account, deepcopy(portfolio))


def dividend(symbol, amount, at, event_id):
    return dict(id=event_id, kind='DIVIDEND', symbol=symbol, net_amount=str(amount), received_at=at,
                source='broker', status='completed')


def test_anchor_own_order_is_never_treated_as_manual(world):
    broker, opening, db = world
    with db:
        db.execute('CREATE TABLE native_intents (ref TEXT PRIMARY KEY, state TEXT NOT NULL, order_json TEXT NOT NULL, broker_id TEXT)')
        db.execute("INSERT INTO native_intents VALUES ('ref-1','FILLED','{}','rh-1')")
    snap = broker.snapshot
    for tag in (dict(ref_id='ref-1'), dict(id='rh-1')):
        snap['orders'] = [dict(equity('VOO', 'buy', '0.025', '600'), **tag)]
        snap['positions'] = {'VOO': dict(quantity='0.025', sellable='0.025')}
        snap['funds'].update(cash='71.63')
        with pytest.raises(ValueError, match='sleeve_positions_unreconciled'):
            reconciled_books(db, opening, snap, NOW + timedelta(minutes=6), isolate_unattributed_increase=True)


def test_dividend_on_user_only_shares_does_not_block_and_never_reaches_quant(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['orders'] = [equity('AAPL', 'buy', '0.1', '200')]
    snap['positions'] = {'AAPL': dict(quantity='0.1', sellable='0.1')}
    snap['funds'].update(cash='66.63', safe_settled_cash='66.38')
    at = NOW + timedelta(hours=6)
    fold(db, '2026-11-23', at.isoformat(), reconciled_books(db, opening, snap, at, isolate_unattributed_increase=True))
    snap['external_cash_events'] = [dividend('AAPL', '0.50', (at + timedelta(days=1)).isoformat(), 'div-1')]
    snap['funds'].update(cash='67.13')
    books = reconciled_books(db, opening, snap, at + timedelta(days=2), isolate_unattributed_increase=True)
    assert books['cash_cents'] == {'CORE': 0, 'QUANT': 8638}
    assert books['outside_cash_cents'] == -1925 and books['outside_positions'] == {'AAPL': '0.1'}
    assert books['unallocated_cash_cents'] == 0


def test_core_cash_carries_outside_debt_and_dividend_pool_is_capped(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['option_orders'] = [option('buy', '0.82', 'o1')]
    snap['funds'].update(cash='4.63', safe_settled_cash='4.38', outside_value='82')
    at = NOW + timedelta(hours=6)
    fold(db, '2026-11-23', at.isoformat(), reconciled_books(db, opening, snap, at, isolate_unattributed_increase=True))
    # A $100 core dividend arrives: it first pays the user's $81.75 OUTSIDE debt, never QUANT's cash.
    snap['external_cash_events'] = [dividend('VOO', '100', (at + timedelta(days=1)).isoformat(), 'div-2')]
    snap['funds'].update(cash='104.63', safe_settled_cash='104.38')
    books = reconciled_books(db, opening, snap, at + timedelta(days=2), isolate_unattributed_increase=True)
    assert books['cash_cents'] == {'CORE': 1825, 'QUANT': 8638} and books['outside_cash_cents'] == 0
    assert books['core_dividend_cents'] == 1800


def test_missing_option_history_cannot_explain_a_shortfall(world):
    broker, opening, db = world
    snap = broker.snapshot
    snap['option_orders'] = None
    snap['funds'].update(cash='4.63')
    with pytest.raises(ValueError, match='cash_flow_requires_reconciliation'):
        reconciled_books(db, opening, snap, NOW, isolate_unattributed_increase=True)
