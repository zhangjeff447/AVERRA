from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import sqlite3

import pytest

from fill_sandbox import reconcile_native_order
from anchor_broker import NativeOrderWriter
from native_order import execute
from native_notifications import deliver_fill
from ledger_rollforward import rollforward
from test_paper_forward import FROZEN_SHA, NOW as OPEN_NOW, TRACKS

NOW = OPEN_NOW.replace(hour=10)


class BrokerFixture:
    account = 'paper-account'
    expected_account_hash = sha256(account.encode()).hexdigest()

    def __init__(self):
        at = NOW.isoformat()
        self.snapshot = dict(as_of=at, account_hash=self.expected_account_hash, complete_orders=True,
                             pending_approvals=[], orders=[], positions={}, funds={'safe_settled_cash': '86.38'},
                             quotes={'CRWD': {'timestamp': at, 'source': 'broker_mcp', 'is_realtime': True,
                                              'is_stale': False, 'bid': '249', 'ask': '250', 'last': '250'}})

    def read(self, symbols):
        return deepcopy(self.snapshot)


@pytest.fixture
def case():
    broker = BrokerFixture()
    decision = {'strategy_sha256': FROZEN_SHA, 'funding_mode': TRACKS[0], 'signal_through': '2026-11-20',
                'volatility_allows_quant_buy': True, 'eligible_buys': ['CRWD'],
                'order': {'id': 'sample-entry', 'symbol': 'CRWD', 'side': 'BUY', 'book': 'QUANT',
                          'budget_cents': 6000},
                'books': {'as_of': NOW.isoformat(), 'account_hash': broker.expected_account_hash,
                          'positions': {'CORE': {}, 'QUANT': {}}, 'cash_cents': {'CORE': 25, 'QUANT': 8638}}}
    return broker, decision


class NativeFixture:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, name, params):
        self.calls.append((name, params))
        if name == 'review_equity_order':
            return dict(data=dict(symbol='CRWD', side='buy', type='market', dollar_amount='60', order_checks={},
                                  quote_data=dict(state='active', has_traded=True, ask_price='250')))
        if self.error:
            raise self.error
        return {'data': {'order': {'id': 'paper-native-1'}}}


def test_native_order_to_fill_and_pending_notification(tmp_path, case):
    path = tmp_path / 'native.sqlite'
    broker, decision = case
    writer = NativeFixture()
    transport = type('NativeFixtureTransport', (), {'call_tool': staticmethod(writer)})()
    venue = NativeOrderWriter(transport, broker.expected_account_hash, lambda r: r, now=lambda: NOW)
    assert execute(path, broker, venue, decision, lambda _: decision, now=lambda: NOW) == 'SUBMITTED'
    assert [name for name, _ in writer.calls] == ['review_equity_order', 'place_equity_order']
    ref = writer.calls[-1][1]['ref_id']
    execution = {'id':'fill-native-1', 'timestamp':NOW.isoformat(), 'currency':'USD',
                 'quantity':'.24', 'price':'250', 'fees':'0'}
    receipt = {'id':'paper-native-1', 'ref_id': ref, 'symbol':'CRWD', 'side':'buy', 'state':'filled',
               'executions':[execution], 'cumulative_quantity':'.24'}
    assert reconcile_native_order(path, ref, [receipt], complete=True) == 'FILLED'
    assert reconcile_native_order(path, ref, [receipt], complete=True) == 'FILLED'
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT fill_id, status FROM anchor_fill_outbox').fetchall() == [('fill-native-1', 'PENDING')]
        opening = dict(account_hash=broker.expected_account_hash,
                       opening_snapshot=dict(asof=(NOW-timedelta(seconds=1)).isoformat(), books={
                           'CORE': {'cash_cents': 25, 'positions': {}},
                           'QUANT': {'cash_cents': 8638, 'positions': {}}}))
        sleeve_state = rollforward(db, opening, NOW)
        assert sleeve_state['cash_cents'] == {'CORE': 25, 'QUANT': 2638}
        assert sleeve_state['positions']['QUANT'] == {'CRWD': '0.24'}
        assert sleeve_state['applied_fill_ids'] == ['fill-native-1']
    notices = []

    def send(body):
        notices.append(body)
        return {'state': 'SENT', 'message_id': 17}

    assert deliver_fill(path, 'fill-native-1', send) == 'SENT'
    assert deliver_fill(path, 'fill-native-1', send) == 'SENT'
    assert len(notices) == 1 and '买入 CRWD $60.00' in notices[0]
    decision['order']['id'] = 'next-plan'
    assert execute(path, broker, writer, decision, lambda _: decision, now=lambda: NOW) == 'WAIT_FILLED_CASH_NOT_RECONCILED'
    assert len(writer.calls) == 2


def test_native_timeout_does_not_resubmit_on_restart(tmp_path, case):
    broker, decision = case
    writer = NativeFixture(TimeoutError())
    path = tmp_path / 'native.sqlite'
    for _ in range(2):
        assert execute(path, broker, writer, decision, lambda _: decision, now=lambda: NOW) == 'EXECUTION_UNKNOWN'
    assert len(writer.calls) == 2
    ref = writer.calls[-1][1]['ref_id']
    receipt = {'id':'paper-native-1', 'ref_id':ref, 'symbol':'CRWD', 'side':'buy', 'state':'canceled',
               'executions':[], 'cumulative_quantity':'0'}
    assert reconcile_native_order(path, ref, [receipt], complete=True) == 'CANCELED'


def test_refreshed_funds_are_checked_before_submit(tmp_path, case):
    broker, decision = case
    writer = NativeFixture()

    def withdraw(name, params):
        response = writer(name, params)
        broker.snapshot['funds']['safe_settled_cash'] = '59.99'
        return response

    with pytest.raises(ValueError, match='sleeve_cash_unreconciled'):
        execute(tmp_path / 'native.sqlite', broker, withdraw, decision, lambda _: decision, now=lambda: NOW)
    assert [name for name, _ in writer.calls] == ['review_equity_order']


def test_no_core_sell_or_cross_account_call(tmp_path, case):
    broker, decision = case
    writer = NativeFixture()
    path = tmp_path / 'native.sqlite'
    order = decision['order']
    order.update(symbol='SMH', side='SELL', book='QUANT')
    with pytest.raises(ValueError, match='core_order_policy'):
        execute(path, broker, writer, decision, lambda _: decision, now=lambda: NOW)
    order.update(symbol='CRWD', side='BUY')
    broker.account = 'other-account'
    with pytest.raises(ValueError, match='write_account_binding_changed'):
        execute(path, broker, writer, decision, lambda _: decision, now=lambda: NOW)
    assert writer.calls == []


@pytest.mark.parametrize('changes,error', [
    ({'funding_mode': TRACKS[1]}, 'frozen_live_strategy_decision_required'),
    ({'signal_through': '2026-11-19'}, 'frozen_live_strategy_decision_required'),
    ({'volatility_allows_quant_buy': False}, 'no_verified_quant_buy_signal'),
    ({'eligible_buys': ['AMGN']}, 'no_verified_quant_buy_signal'),
])
def test_backup_or_unqualified_signal_cannot_reach_broker(tmp_path, case, changes, error):
    broker, decision = case
    decision.update(changes)
    writer = NativeFixture()
    with pytest.raises(ValueError, match=error):
        execute(tmp_path / 'native.sqlite', broker, writer, decision, lambda _: decision, now=lambda: NOW)
    assert writer.calls == []


def test_telegram_timeout_is_never_resent(tmp_path):
    path = tmp_path / 'notice.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE anchor_fill_outbox (fill_id, body, status, message_id)')
        db.execute("INSERT INTO anchor_fill_outbox VALUES ('f', 'paper fill', 'PENDING', NULL)")
    attempts = []

    def timeout(body):
        attempts.append(body)
        raise TimeoutError()

    assert deliver_fill(path, 'f', timeout) == 'UNKNOWN'
    assert deliver_fill(path, 'f', timeout) == 'UNKNOWN'
    assert attempts == ['paper fill']


@pytest.mark.parametrize('side',['BUY','SELL'])
def test_native_writer_blocks_quant_orders_when_window_closed(case, side):
    from native_order import order_payload

    broker, decision = case
    order = decision['order']
    if side=='SELL':
        order.pop('budget_cents')
        order.update(side=side,quantity='.2')
    params,_ = order_payload(order,broker.account)
    writer = NativeFixture()
    transport = type('NativeFixtureTransport', (), {'call_tool':staticmethod(writer)})()
    venue = NativeOrderWriter(transport,broker.expected_account_hash,lambda r:r,
                              now=lambda:NOW.replace(hour=15,minute=30))
    for tool, arguments in (('review_equity_order',params),
                            ('place_equity_order',dict(params,ref_id='f0fb9fb2-3429-4116-8c42-a8c6de66618c'))):
        with pytest.raises(ValueError, match='outside_quant_window'):
            venue(tool,arguments)
    assert writer.calls == []


def test_review_crossing_cutoff_rejects_without_submission(tmp_path,case):
    broker,decision = case
    start = NOW.replace(hour=15,minute=29,second=59)
    end = start+timedelta(seconds=1)
    decision['books']['as_of'] = broker.snapshot['as_of'] = start.isoformat()
    broker.snapshot['quotes']['CRWD']['timestamp'] = start.isoformat()
    clock = iter((start,end))
    writer = NativeFixture()
    path = tmp_path/'cutoff.sqlite'
    with pytest.raises(ValueError,match='outside_quant_window'):
        execute(path,broker,writer,decision,lambda _:decision,now=lambda:next(clock))
    assert [name for name,_ in writer.calls] == ['review_equity_order']
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT state FROM native_intents').fetchone()==('REJECTED_BEFORE_SUBMIT',)
