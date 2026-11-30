from datetime import datetime, timedelta
from decimal import Decimal
import sqlite3

import pytest

from anchor_cycle import cycle, reconciled_books
from cash_receipts import import_receipt, record_opening_month
from core_schedule import core_batches
from native_order import execute
from monthly_sweep import record_sweep
from native_notifications import deliver_pending_fills
from paper_forward import FROZEN_SHA
from quant_plan import core_plan
from strategy_b.policy import load_policy
from test_native_order import BrokerFixture


def test_weekly_budget_persists_across_restart_and_mode_change(tmp_path):
    path = tmp_path / 'week.sqlite'
    monday = datetime.fromisoformat('2026-11-23T11:00:00-05:00')
    friday = datetime.fromisoformat('2026-11-27T11:00:00-05:00')
    books = {'cash_cents': {'CORE': 10026}, 'core_dividend_cents': 0}
    broker = {'funds': {'safe_settled_cash': '200'}}
    with sqlite3.connect(path) as db:
        assert core_batches(db, books, broker, monday, {'VOO': '.80', 'SMH': '.20'}) == {
            'WEEKLY': {'VOO': 4000, 'SMH': 1000}}
    books['cash_cents']['CORE'] = 20026
    with sqlite3.connect(path) as db:
        assert core_batches(db, books, broker, friday, {'VOO': '.10', 'SMH': '.90'}) == {
            'WEEKLY': {'VOO': 500, 'SMH': 4501}}
        assert db.execute('SELECT budget FROM anchor_core_weeks').fetchone() == (10001,)


@pytest.mark.parametrize('source', ['WEEKLY', 'DIVIDEND'])
def test_core_execution_reconciles_partial_and_deduplicates_after_restart(tmp_path, source):
    hour = 11 if source == 'WEEKLY' else 13
    now = datetime.fromisoformat(f'2026-11-23T{hour}:00:00-05:00')
    broker = BrokerFixture()
    snapshot = broker.snapshot
    snapshot['as_of'] = now.isoformat()
    snapshot['funds'].update(cash='186.63', safe_settled_cash='186.38')
    for s in ('VOO', 'SMH'):
        snapshot['quotes'][s] = dict(snapshot['quotes']['CRWD'], timestamp=now.isoformat())
    opening = dict(account_hash=broker.expected_account_hash, opening_snapshot=dict(
        asof=(now-timedelta(hours=1)).isoformat(), books={
            'CORE': dict(cash_cents=25, positions={}), 'QUANT': dict(cash_cents=8638, positions={})}))
    event = dict(id='broker-001', net_amount='100', received_at=(now-timedelta(minutes=1)).isoformat(),
                 currency='USD', kind='DEPOSIT' if source == 'WEEKLY' else 'DIVIDEND',
                 status='completed', source='broker')
    if source == 'DIVIDEND':
        event['symbol'] = 'SMH'
    path = tmp_path/'anchor.sqlite'
    with sqlite3.connect(path) as db:
        for _ in range(2):
            import_receipt(db, dict(account_hash=opening['account_hash'], event=event), b'fixture',
                           account_hash=opening['account_hash'], checked_at=now)
    snapshot['external_cash_events'] = [event]
    frame = dict(strategy_sha256=FROZEN_SHA, known_through='2026-11-20', regime='DEFENSIVE',
                 regimes_by_close={'2026-11-20': 'DEFENSIVE'}, paused=False, stress=True, targets={}, market={})
    submitted = []

    def venue(method, params):
        if method == 'review_equity_order':
            return dict(data=dict(symbol=params['symbol'], side='buy', type='market',
                                  dollar_amount=params['dollar_amount'], order_checks={},
                                  quote_data=dict(state='active', has_traded=True, ask_price='250')))
        submitted.append(params)
        return {'data': {'order': {'id': f'order-{len(submitted)}'}}}

    policy = load_policy()
    with sqlite3.connect(path) as db:
        books = reconciled_books(db, opening, snapshot, now, frame['regimes_by_close'])
        decision = core_plan(frame, books, snapshot, now, policy, db)['decisions'][0]
    decision['order']['budget_cents'] += 1
    with pytest.raises(ValueError, match='core_order_exceeds_reconciled_batch'):
        execute(path, broker, venue, decision, lambda _: decision, now=lambda: now)
    assert not submitted

    run = lambda: cycle(path, broker, opening, frame, policy, writer=venue, now=lambda: now)
    assert run()['status'] == 'SUBMITTED'
    first_amount = Decimal(submitted[0]['dollar_amount'])
    assert first_amount == (40 if source == 'WEEKLY' else 80)
    # The first order partially fills, then the balance is released when canceled.
    quantity = first_amount / 500
    fill = dict(id='partial-1', timestamp=now.isoformat(), currency='USD', quantity=str(quantity), price='250', fees='0')
    receipt = dict(id='order-1', ref_id=submitted[0]['ref_id'], symbol='VOO', side='buy', state='confirmed',
                   executions=[fill], cumulative_quantity=str(quantity))
    snapshot['orders'] = [receipt]
    assert run()['reconciled_existing_order']
    assert len(submitted) == 1
    receipt['state'] = 'canceled'
    settled = Decimal('186.38') - first_amount / 2
    snapshot['funds'].update(cash=str(settled + Decimal('.25')), safe_settled_cash=str(settled))
    snapshot['positions']['VOO'] = dict(quantity=str(quantity), sellable=str(quantity))
    assert run()['status'] == 'CANCELED'
    assert run()['status'] == 'SUBMITTED'
    assert [p['symbol'] for p in submitted] == ['VOO', 'SMH']
    assert Decimal(submitted[1]['dollar_amount']) == (10 if source == 'WEEKLY' else 20)
    notices = []

    def sender(body):
        notices.append(body)
        return {'state': 'SENT', 'message_id': 'simulated-1'}

    assert deliver_pending_fills(path, sender) == ['SENT']
    assert not deliver_pending_fills(path, sender)
    assert len(notices) == 1
    with sqlite3.connect(path) as db:
        books = reconciled_books(db, opening, snapshot, now, frame['regimes_by_close'])
        assert books['cash_cents']['QUANT'] == 8638
        assert books['core_dividend_cents'] == (0 if source == 'WEEKLY' else 6000)


def test_bull_deposit_and_released_sweep_are_spendable_once(tmp_path):
    path = tmp_path/'roll.sqlite'
    broker = BrokerFixture()
    start = datetime.fromisoformat('2026-11-30T12:00:00-05:00')
    close = datetime.fromisoformat('2026-12-04T16:01:00-05:00')
    next_week = datetime.fromisoformat('2026-12-07T11:00:00-05:00')
    opening = dict(account_hash=broker.expected_account_hash, opening_snapshot=dict(asof=start.isoformat(),
        books={'CORE': dict(cash_cents=25, positions={}), 'QUANT': dict(cash_cents=8638, positions={})}))
    event = dict(id='monthly-1', net_amount='900', received_at=(close-timedelta(hours=2)).isoformat(),
                 currency='USD', kind='DEPOSIT', status='completed', source='broker')
    snapshot = broker.snapshot
    snapshot['external_cash_events'] = [event]
    snapshot['funds'].update(cash='986.63', safe_settled_cash='986.38')
    regimes = {'2026-12-03': 'STRONG_BULL'}
    with sqlite3.connect(path) as db:
        state = reconciled_books(db, opening, snapshot, close, regimes)
        assert state['cash_cents'] == {'CORE': 35025, 'QUANT': 63638}
    for _ in range(2):
        assert record_sweep(path,[event],state,regime='STRONG_BULL',opening_at=start,at=close,t0_used_cents=0) == 8409
    with sqlite3.connect(path) as db:
        state = reconciled_books(db, opening, snapshot, next_week, regimes)
        assert state['cash_cents'] == {'CORE': 43434, 'QUANT': 55229}
        batches = core_batches(db,state,snapshot,next_week,{'VOO':'.1','SMH':'.9'})
        assert sum(batches['WEEKLY'].values()) == 21704
        assert state['core_dividend_cents'] == 0


def test_cutover_month_requires_evidence_and_only_allocates_new_cash(tmp_path):
    broker = BrokerFixture()
    opening = dict(account_hash=broker.expected_account_hash, deposit={'amount_cents':8638},
                   opening_snapshot=dict(asof='2026-11-23T14:00:00-05:00', books={
                       'CORE':dict(cash_cents=25,positions={}), 'QUANT':dict(cash_cents=8638,positions={})}))
    snapshot = broker.snapshot
    snapshot['funds'].update(cash='186.63', safe_settled_cash='186.38')
    snapshot['external_cash_events'] = [dict(id='after',kind='DEPOSIT',net_amount='100',
        status='completed',source='broker',received_at='2026-11-24T10:00:00-05:00')]
    now = datetime.fromisoformat('2026-11-24T11:00:00-05:00')
    with sqlite3.connect(tmp_path/'start.sqlite') as db:
        with pytest.raises(ValueError, match='cutover_month_ordinary_deposits_require_reconciliation'):
            reconciled_books(db,opening,snapshot,now)
        record_opening_month(db,opening['account_hash'],'2026-11',28000,'DEFENSIVE',b'synthetic statement')
        assert reconciled_books(db,opening,snapshot,now)['cash_cents'] == {'CORE':2025,'QUANT':16638}
