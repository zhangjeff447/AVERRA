"""Reconcile simulated native receipts and persist deduplicated local previews."""
from contextlib import closing
from datetime import datetime, timezone
import json

from etf.journal import Journal

from paper_forward import authorize_equity_side, shares


def preview(plan, fill):
    symbol, side = plan['symbol'], plan['side']
    gross, fees, quantity = (shares(fill[k]) for k in ('gross', 'fees', 'quantity'))
    price = gross / quantity
    if side == 'BUY':
        return f'成交｜买入 {symbol} ${gross:.2f}\n成交价 ${price:.2f} · 总成本 ${gross + fees:.2f}'
    basis = shares(plan.get('basis_per_share', '0'))
    if not basis and plan.get('l2r'):
        reason = {'switch': '换仓', 'up': '调仓', 'down': '调仓'}.get(plan['l2r'], 'L2R')
        return f'成交｜卖出 {symbol} ${gross:.2f}（L2R {reason}）\n成交价 ${price:.2f}'
    if not basis:
        raise ValueError('sell_basis_unverified')
    cost = basis * quantity
    pnl = gross - fees - cost
    return (f'成交｜卖出 {symbol} ${gross:.2f}\n成交价 ${price:.2f} · 成本价 ${basis:.2f} · '
            f'盈亏 {pnl:+.2f} 美元（{pnl / cost:+.2%}）')


def reconcile_paper_order(path, ref, native_receipts, *, complete):
    """Feed the same reconcile engine used by the original broker integration."""
    return _reconcile_order(path, ref, native_receipts, complete=complete, native=False)


def with_execution_currency(receipts):
    """2026-12-01: Robinhood MCP equity executions carry no ``currency`` field (first live fill, ABBV).

    The account is verified USD-only on every read (anchor_broker.cash_components), so a missing execution
    currency is USD, unless the order itself names another currency. A currency that is present is never
    changed, so a non-USD fill is still rejected by the journal. The caller's receipts are not modified.
    """
    if not isinstance(receipts, list):
        return receipts
    out = []
    for order in receipts:
        if not isinstance(order, dict) or not isinstance(order.get('executions'), list):
            out.append(order)
            continue
        named = (order.get('dollar_based_amount') or {}).get('currency_code') if isinstance(
            order.get('dollar_based_amount'), dict) else None
        if named not in (None, 'USD'):
            out.append(order)
            continue
        executions = [dict(fill, currency='USD') if isinstance(fill, dict) and 'currency' not in fill else fill
                      for fill in order['executions']]
        out.append(dict(order, executions=executions))
    return out


def reconcile_native_order(path, ref, native_receipts, *, complete):
    """Record authentic receipts from the appointed runner's broker read."""
    return _reconcile_order(path, ref, native_receipts, complete=complete, native=True)


def _reconcile_order(path, ref, native_receipts, *, complete, native):
    journal = Journal(path)
    with closing(journal.db) as db:
        if journal.halt_reason():
            raise ValueError('fill_reconciliation_halted')
        if native:
            table, outbox, status_on_insert = 'native_intents', 'anchor_fill_outbox', 'PENDING'
            row = db.execute('SELECT * FROM native_intents WHERE ref = ?', (ref,)).fetchone()
            if row is None or row['state'] in ('RESERVED', 'REJECTED_BEFORE_SUBMIT'):
                raise ValueError('submit_attempt_unverified')
            order = json.loads(row['order_json'])
            from native_order import order_payload
            _, plan = order_payload(order, 'RECONCILIATION_ONLY')
            plan['book'] = order['book']
            if 'core_source' in order:
                plan['core_source'] = order['core_source']
            if 't0_authorization' in order:
                plan['t0_authorization'] = order['t0_authorization']
            if 'basis_per_share' in order:
                plan['basis_per_share'] = order['basis_per_share']
            if 'l2r' in order:
                plan['l2r'] = order['l2r']
        else:
            table, outbox, status_on_insert = 'sandbox_intents', 'anchor_preview_outbox', 'LOCAL_PREVIEW'
            row = db.execute('SELECT * FROM sandbox_intents WHERE ref = ?', (ref,)).fetchone()
            if row is None or row['attempts'] != 1:
                raise ValueError('submit_attempt_unverified')
            plan = json.loads(row['plan'])
        authorize_equity_side(plan['symbol'], plan['side'], core_sell_ok=plan.get('l2r') == 'up')
        # 2026-12-01: Robinhood MCP does not keep the ref_id sent with place_equity_order; it assigns its own
        # (first live native fill: sent d9578098-…, receipt carried 01a2323a-…). The broker order id returned by
        # place for this very reference is the binding, so a different broker ref_id is expected. It is still a
        # conflict if that receipt carries one of this journal's other references.
        others = set()
        if native:
            others = {r for (r,) in db.execute('SELECT ref FROM native_intents WHERE ref != ?', (ref,))}
        for receipt in native_receipts:
            if row['broker_id'] and receipt.get('id') == row['broker_id'] and receipt.get('ref_id') not in (None, ref) and (
                    not native or receipt.get('ref_id') in others):
                raise ValueError('broker_receipt_ref_conflict')
        with journal.transaction():
            db.execute(f'''CREATE TABLE IF NOT EXISTS {outbox} (
                fill_id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT NOT NULL, message_id TEXT
            )''')
            db.execute('''INSERT INTO etf_intents
                (id, decision_id, symbol, side, amount, quantity, status,
                 broker_id, attempts, created_at, plan)
                VALUES (?, ?, ?, ?, ?, ?, 'SUBMITTING', ?, 1, ?, ?)
                ON CONFLICT(id) DO NOTHING''', (ref, ref, plan['symbol'], plan['side'],
                plan.get('amount', '0'), plan.get('quantity', '0'), row['broker_id'],
                datetime.now(timezone.utc).isoformat(), json.dumps(plan, sort_keys=True)))
        if native:
            native_receipts = with_execution_currency(native_receipts)
        journal.reconcile(native_receipts, complete=complete)
        status = journal.get(ref)['status']
        with journal.transaction():
            if status != 'RECONCILIATION_REQUIRED':
                for fill in db.execute('SELECT * FROM etf_fills WHERE intent_id = ?', (ref,)):
                    db.execute(f'''INSERT INTO {outbox} (fill_id, body, status) VALUES (?, ?, ?)
                               ON CONFLICT(fill_id) DO NOTHING''',
                               (fill['id'], ('Agent ' if native else '') + preview(plan, fill), status_on_insert))
            db.execute(f'UPDATE {table} SET state = ? WHERE ref = ?', (status, ref))
        return status
