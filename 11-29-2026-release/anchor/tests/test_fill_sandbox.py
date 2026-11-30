import sqlite3

import pytest

from fill_sandbox import preview, reconcile_paper_order
from order_sandbox import exercise
from test_order_sandbox import initial, venue
from test_paper_forward import NOW, packet
from paper_forward import TRACKS


def test_partial_and_final_fill_only_generate_one_preview_per_fill(tmp_path, initial):
    path = tmp_path / 'orders.sqlite'
    simulator = venue()
    assert exercise(path, simulator, initial, lambda: initial, lambda: NOW, 'q1') == 'SUBMITTED'
    ref = simulator.calls[-1][1]['ref_id']
    first = dict(id='paper-f1', timestamp=NOW.isoformat(), currency='USD', price='250', quantity='.10', fees='0')
    second = dict(first, id='paper-f2', quantity='.14')
    receipt = dict(id='paper-1', ref_id=ref, symbol='AAPL', side='buy', state='partially_filled',
                   executions=[first], cumulative_quantity='.10')
    assert reconcile_paper_order(path, ref, [receipt], complete=True) == 'PARTIALLY_FILLED'
    assert reconcile_paper_order(path, ref, [receipt], complete=True) == 'PARTIALLY_FILLED'
    receipt.update(state='filled', executions=[first, second], cumulative_quantity='.24')
    assert reconcile_paper_order(path, ref, [receipt], complete=True) == 'FILLED'
    assert reconcile_paper_order(path, ref, [receipt], complete=True) == 'FILLED'
    with sqlite3.connect(path) as db:
        rows = db.execute('SELECT fill_id, body FROM anchor_preview_outbox ORDER BY fill_id').fetchall()
    assert [r[0] for r in rows] == ['paper-f1', 'paper-f2']
    assert '买入 AAPL $25.00' in rows[0][1]
    assert '买入 AAPL $35.00' in rows[1][1]
    followup = venue()
    initial['tracks'][TRACKS[0]]['orders'][0]['id'] = 'q2'
    assert exercise(path, followup, initial, lambda: initial, lambda: NOW, 'q2') == 'WAIT_FILLED_CASH_NOT_RECONCILED'
    assert not followup.calls


def test_sell_preview_reports_pnl_after_fee():
    body = preview(dict(symbol='CRWD', side='SELL', basis_per_share='80'),
                   dict(gross='100', fees='1', quantity='1'))
    assert '卖出 CRWD $100.00' in body
    assert '成本价 $80.00' in body
    assert '+19.00 美元（+23.75%）' in body


def test_cumulative_fill_mismatch_persists_halt_and_keeps_outbox_empty(tmp_path, initial):
    path = tmp_path / 'orders.sqlite'
    simulator = venue()
    exercise(path, simulator, initial, lambda: initial, lambda: NOW, 'q1')
    ref = simulator.calls[-1][1]['ref_id']
    fill = dict(id='paper-f1', timestamp=NOW.isoformat(), currency='USD', price='250', quantity='.10', fees='0')
    receipt = dict(id='paper-1', ref_id=ref, symbol='AAPL', side='buy', state='filled',
                   executions=[fill], cumulative_quantity='.12')
    assert reconcile_paper_order(path, ref, [receipt], complete=True) == 'RECONCILIATION_REQUIRED'
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT count(*) FROM anchor_preview_outbox').fetchone() == (0,)
    receipt['cumulative_quantity'] = '.10'
    with pytest.raises(ValueError, match='fill_reconciliation_halted'):
        reconcile_paper_order(path, ref, [receipt], complete=True)
