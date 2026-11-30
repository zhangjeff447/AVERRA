from copy import deepcopy
from datetime import timedelta
import sqlite3

import pytest

from order_sandbox import SimulatedVenue, exercise
from test_paper_forward import NOW, TRACKS, packet


@pytest.fixture
def initial(packet):
    packet['opening_snapshot'].update(pending_approvals=[], margin_used_cents=0,
                                      unleveraged_buying_power_cents=8663, sellable_shares={})
    return packet


def venue(response=None):
    preview = dict(data=dict(symbol='AAPL', side='buy', type='market', dollar_amount='60',
                             order_checks={}, quote_data=dict(state='active', has_traded=True, ask_price='250')))
    return SimulatedVenue(preview, response if response is not None else {'data': {'order': {'id': 'paper-1'}}})


def test_market_order_shape_and_submit_once_after_restart(tmp_path, initial):
    path = tmp_path / 'intent.db'
    first = venue()
    assert exercise(path, first, initial, lambda: initial, lambda: NOW, 'q1') == 'SUBMITTED'
    review, submit = first.calls
    assert review == ('review', dict(account_number='SIMULATED', symbol='AAPL', side='buy', type='market',
                                     market_hours='regular_hours', time_in_force='gfd', dollar_amount='60'))
    assert submit[0] == 'submit' and len(submit[1]['ref_id']) == 36
    assert {k: v for k, v in submit[1].items() if k != 'ref_id'} == review[1]
    reopened = venue()
    assert exercise(path, reopened, initial, lambda: initial, lambda: NOW, 'q1') == 'SUBMITTED'
    assert reopened.calls == []


@pytest.mark.parametrize('reply,state', [
    (TimeoutError(), 'EXECUTION_UNKNOWN'),
    ({'ok': False}, 'EXECUTION_UNKNOWN'),
    ({'data': {'approval_required': True}}, 'AWAITING_USER_APPROVAL'),
])
def test_uncertain_or_approval_blocks_different_order_after_restart(tmp_path, initial, reply, state):
    path = tmp_path / 'intent.db'
    assert exercise(path, venue(reply), initial, lambda: initial, lambda: NOW, 'q1') == state
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT state, attempts FROM sandbox_intents').fetchall() == [(state, 1)]
    initial['tracks'][TRACKS[0]]['orders'][0]['id'] = 'q2'
    reopened = venue()
    assert exercise(path, reopened, initial, lambda: initial, lambda: NOW, 'q2') == 'WAIT_UNRESOLVED_INTENT'
    assert reopened.calls == []


def test_post_preview_cash_rechecked(tmp_path, initial):
    latest = deepcopy(initial)
    latest['opening_snapshot']['unleveraged_buying_power_cents'] = 5999
    simulated = venue()
    with pytest.raises(ValueError, match='buying_power_shortfall'):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: latest, lambda: NOW, 'q1')
    assert [call[0] for call in simulated.calls] == ['review']


def test_post_preview_checks_plan_identity(tmp_path, initial):
    latest = deepcopy(initial)
    latest['tracks'][TRACKS[0]]['orders'][0]['budget_cents'] = 5900
    simulated = venue()
    with pytest.raises(ValueError, match='fresh_plan_changed'):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: latest, lambda: NOW, 'q1')
    assert [call[0] for call in simulated.calls] == ['review']


def test_post_preview_checks_quote_age(tmp_path, initial):
    latest = deepcopy(initial)
    new_time = NOW + timedelta(seconds=40)
    latest['opening_snapshot']['asof'] = new_time.isoformat()
    clock = iter((NOW, new_time))
    simulated = venue()
    with pytest.raises(ValueError, match='stale_or_future_evidence'):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: latest, lambda: next(clock), 'q1')
    assert [call[0] for call in simulated.calls] == ['review']


def test_preview_mismatch_stops_submit(tmp_path, initial):
    simulated = venue()
    simulated.preview_response['data']['dollar_amount'] = '59.99'
    with pytest.raises(ValueError, match='preview_amount_mismatch'):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: initial, lambda: NOW, 'q1')
    assert [call[0] for call in simulated.calls] == ['review']


@pytest.mark.parametrize('changes,reason', [
    (dict(book='CORE', symbol='VOO', side='SELL'), 'core_order_policy'),
    (dict(symbol='MSFT'), 'quant_symbol_not_eligible'),
    (dict(budget_cents=8639), 'buy_exceeds_sleeve_cash'),
    (dict(side='SELL', quantity='1'), 'sell_exceeds_sleeve_shares'),
])
def test_order_policy_blocks_before_preview(tmp_path, initial, changes, reason):
    initial['tracks'][TRACKS[0]]['orders'][0].update(changes)
    simulated = venue()
    with pytest.raises(ValueError, match=reason):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: initial, lambda: NOW, 'q1')
    assert simulated.calls == []


def test_sandbox_rejects_external_venue(tmp_path, initial):
    with pytest.raises(TypeError, match='sandbox_venue_required'):
        exercise(tmp_path / 'intent.db', object(), initial, lambda: initial, lambda: NOW, 'q1')


def test_sell_uses_share_quantity_and_broker_sellable_amount(tmp_path, initial):
    snapshot = initial['opening_snapshot']
    snapshot['books']['QUANT']['positions']['AAPL'] = snapshot['broker_positions']['AAPL'] = '0.4'
    snapshot['sellable_shares']['AAPL'] = '0.2'
    order = initial['tracks'][TRACKS[0]]['orders'][0]
    order.update(side='SELL', quantity='0.3')
    del order['budget_cents']
    simulated = venue()
    with pytest.raises(ValueError, match='sellable_shares_shortfall'):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: initial, lambda: NOW, 'q1')
    assert simulated.calls == []
    order['quantity'] = '0.2'
    simulated.preview_response['data'].update(side='sell', quantity='0.2')
    simulated.preview_response['data']['quote_data']['bid_price'] = '249'
    assert exercise(tmp_path / 'intent.db', simulated, initial, lambda: initial, lambda: NOW, 'q1') == 'SUBMITTED'
    assert simulated.calls[-1][1]['quantity'] == '0.2'
    assert 'dollar_amount' not in simulated.calls[-1][1]


@pytest.mark.parametrize('field,value,reason', [
    ('margin_used_cents', 1, 'margin_in_use'),
    ('pending_approvals', ['pending'], 'pending_approval'),
])
def test_account_risk_blocks_before_preview(tmp_path, initial, field, value, reason):
    initial['opening_snapshot'][field] = value
    simulated = venue()
    with pytest.raises(ValueError, match=reason):
        exercise(tmp_path / 'intent.db', simulated, initial, lambda: initial, lambda: NOW, 'q1')
    assert simulated.calls == []


def test_submit_state_survives_process_interruption(tmp_path, initial, monkeypatch):
    path = tmp_path / 'intent.db'
    simulated = venue()

    def interrupt(params):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT state, attempts FROM sandbox_intents').fetchone() == ('SUBMITTING', 1)
        raise KeyboardInterrupt()

    monkeypatch.setattr(simulated, 'submit', interrupt)
    with pytest.raises(KeyboardInterrupt):
        exercise(path, simulated, initial, lambda: initial, lambda: NOW, 'q1')
    assert exercise(path, simulated, initial, lambda: initial, lambda: NOW, 'q1') == 'SUBMITTING'
