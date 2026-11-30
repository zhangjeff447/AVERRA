from copy import deepcopy
import sqlite3

import pytest

from etf.cycle import account_symbols
from matched_forward import run_stress_session
from opening_ledger import prepare_opening, seal_opening
from test_paper_forward import NOW, TRACKS

ACCOUNT = 'a' * 64


@pytest.fixture
def raw():
    at = NOW.isoformat()
    positions = {s: {'quantity': '0', 'shares_available_for_sells': '0'} for s in account_symbols()}
    positions['VOO'] = {'quantity': '1', 'shares_available_for_sells': '1'}
    quotes = {s: dict(source='broker_mcp', is_realtime=True, is_stale=False,
                      timestamp=at, last='200', bid='199.99', ask='200.01') for s in positions}
    event = dict(id='paper-deposit-1', source='broker', kind='DEPOSIT', status='completed',
                 currency='USD', net_amount='86.38', received_at=at)
    return dict(source='broker_mcp', scope='ETF_ONLY', account_hash=ACCOUNT, complete_orders=True,
                orders=[], pending_approvals=[], as_of=at, account_type='limited_margin',
                agentic_confirmed=True, positions=positions, quotes=quotes, reported_net_assets='286.63',
                funds=dict(account_type='limited_margin', pending_external_credits='0',
                           unsettled_funds='0', margin_used='0', reported_cash='86.63',
                           unleveraged_buying_power='86.63', external_cash_events=[event]))


def test_books_allocate_the_deposit_from_existing_cash_only(raw):
    evidence = prepare_opening(raw, ACCOUNT, NOW)
    snapshot = evidence['opening_snapshot']
    assert snapshot['settled_own_cash_cents'] == 8663
    assert snapshot['unleveraged_buying_power_cents'] == 8638
    assert snapshot['books'] == {'CORE': {'cash_cents': 25, 'positions': {'VOO': '1'}},
                                 'QUANT': {'cash_cents': 8638, 'positions': {}}}
    assert snapshot['first_regular_monthly_installment'] is False


def test_opening_receipt_replay_cannot_credit_twice(tmp_path, raw):
    ledger = tmp_path / 'paper-open.sqlite'
    first = seal_opening(ledger, raw, ACCOUNT, NOW)
    assert seal_opening(ledger, raw, ACCOUNT, NOW) == first
    with sqlite3.connect(ledger) as db:
        assert db.execute('SELECT deposit_id, digest FROM opening').fetchall() == [('paper-deposit-1', first)]
    raw['funds']['external_cash_events'][0]['id'] = 'different-deposit'
    with pytest.raises(ValueError, match='opening_already_sealed'):
        seal_opening(ledger, raw, ACCOUNT, NOW)


def test_identical_duplicate_event_is_deduplicated(raw):
    raw['funds']['external_cash_events'] *= 2
    assert len(prepare_opening(raw, ACCOUNT, NOW)['opening_snapshot']['matched_deposits']) == 1


def test_equal_cash_is_not_evidence_of_transfer(raw):
    del raw['funds']['external_cash_events']
    with pytest.raises(ValueError, match='broker_transfer_history_unavailable'):
        prepare_opening(raw, ACCOUNT, NOW)


@pytest.mark.parametrize('changed,reason', [
    ({'id': 'paper-deposit-2'}, 'matching_broker_transfer_not_unique'),
    ({'net_amount': '86.39'}, 'conflicting_broker_transfer'),
])
def test_conflicting_transfer_blocks(raw, changed, reason):
    events = raw['funds']['external_cash_events']
    events.append(dict(deepcopy(events[0]), **changed))
    with pytest.raises(ValueError, match=reason):
        prepare_opening(raw, ACCOUNT, NOW)


@pytest.mark.parametrize('field,value,reason', [
    ('unsettled_funds', '1', 'opening_has_unsettled_cash'),
    ('unleveraged_buying_power', '86.00', 'settled_cash_cannot_cover_exception'),
    ('pending_external_credits', '86.38', 'pending_external_credit_wait'),
])
def test_funding_risk_blocks_opening(raw, field, value, reason):
    raw['funds'][field] = value
    with pytest.raises(ValueError, match=reason):
        prepare_opening(raw, ACCOUNT, NOW)


def test_stress_paper_same_reconciled_books_for_both_tracks(raw):
    market = dict(session='2026-11-23', previous_session='2026-11-20',
                  stress={'prior_session': '2026-11-20'}, selected=[{'symbol': 'CRWD'}],
                  tracks={mode: {'new_quant_buy_filter': 'WAIT_VOLATILITY_FILTER'} for mode in TRACKS})
    result = run_stress_session(raw, ACCOUNT, market, NOW)
    assert result['eligible_for_live_activation'] is False
    assert result['tracks'][TRACKS[0]] == result['tracks'][TRACKS[1]]
    assert result['tracks'][TRACKS[0]]['orders'] == 0
    assert result['tracks'][TRACKS[0]]['books']['QUANT']['available_cents'] == 8638


@pytest.fixture
def manual_receipt(raw):
    del raw['funds']['external_cash_events']
    return {'source': 'Robinhood app', 'status': 'Completed', 'amount_cents': 8638,
            'initiated_day': '2026-11-23', 'observed_at': NOW.isoformat(), 'account_hash': ACCOUNT,
            'from': 'Individual', 'to': 'MCP', 'image_sha256': 'b' * 64,
            'approved_allocation': 'QUANT_ONLY_ONCE'}


def test_completed_screenshot_seals_once_and_preserves_source(tmp_path, raw, manual_receipt):
    path = tmp_path / 'opening.sqlite'
    opening = prepare_opening(raw, ACCOUNT, NOW, manual_receipt=manual_receipt)
    assert opening['deposit']['source'] == 'owner_supplied_robinhood_receipt'
    assert 'broker_transfer_id' not in opening['deposit']
    assert opening['opening_snapshot']['books']['QUANT']['cash_cents'] == 8638
    assert opening['opening_snapshot']['settled_own_cash_cents'] == 8663
    digest = seal_opening(path, raw, ACCOUNT, NOW, manual_receipt=manual_receipt)
    assert seal_opening(path, raw, ACCOUNT, NOW, manual_receipt=manual_receipt) == digest
    manual_receipt['image_sha256'] = 'c' * 64
    with pytest.raises(ValueError, match='opening_already_sealed'):
        seal_opening(path, raw, ACCOUNT, NOW, manual_receipt=manual_receipt)


@pytest.mark.parametrize('field,value', [
    ('status', 'Pending'), ('to', 'Individual'), ('amount_cents', 8663), ('initiated_day', '2026-11-20'),
])
def test_wrong_manual_receipt_does_not_book_money(raw, manual_receipt, field, value):
    manual_receipt[field] = value
    with pytest.raises(ValueError, match='receipt_does_not_match'):
        prepare_opening(raw, ACCOUNT, NOW, manual_receipt=manual_receipt)


def test_manual_receipt_cannot_override_broker_history(raw, manual_receipt):
    raw['funds']['external_cash_events'] = []
    with pytest.raises(ValueError, match='matching_broker_transfer_not_unique'):
        prepare_opening(raw, ACCOUNT, NOW, manual_receipt=manual_receipt)
