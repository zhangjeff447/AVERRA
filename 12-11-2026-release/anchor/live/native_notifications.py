"""Send one queued fill through the configured Telegram sender, at most once."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import sqlite3

from paper_forward import ET

CORE_MODES = {'DEFENSIVE': '防御', 'RECOVERY': '恢复', 'RISK_ON': '进攻', 'STRONG_BULL': '强牛'}


def bind_telegram_sender(broker):
    from etf.notifications import configure_sender
    from etf.service_reports import send

    configure_sender(broker)
    return lambda text: send(text, broker.adapter)


def core_fill_batch(db, fill_id, now):
    """Wait until the slot and its submitted orders are finished, then collect unsent fills."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_intents'").fetchone():
        return None
    row = db.execute('''SELECT n.order_json FROM etf_fills f JOIN native_intents n ON n.ref=f.intent_id
                        WHERE f.id=?''', (fill_id,)).fetchone()
    if not row:
        return None
    order = json.loads(row[0])
    if order.get('book') != 'CORE' or 'core_regime' not in order:
        return None
    batch = order['id'].rsplit(':', 1)[0]
    slot = batch.rsplit(':', 1)[0]
    began = datetime.fromisoformat(slot).replace(tzinfo=ET)
    if now < began + timedelta(minutes=1):
        return 'WAIT_BATCH'
    prefix = slot + ':%'
    if db.execute('''SELECT 1 FROM native_intents WHERE json_extract(order_json,'$.id') LIKE ?
                     AND state NOT IN ('FILLED','CANCELED','REJECTED','REJECTED_BEFORE_SUBMIT')''', (prefix,)).fetchone():
        return 'WAIT_BATCH'
    rows = db.execute('''SELECT f.id, i.symbol, f.quantity, f.gross, f.fees, json_extract(n.order_json,'$.core_source')
        FROM etf_fills f JOIN native_intents n ON n.ref=f.intent_id JOIN etf_intents i ON i.id=f.intent_id
        JOIN anchor_fill_outbox o ON o.fill_id=f.id
        WHERE json_extract(n.order_json,'$.id') LIKE ? AND o.status='PENDING' ORDER BY f.executed_at, f.id''',
        (prefix,)).fetchall()
    amounts = {}
    for _, symbol, quantity, gross, fees, _ in rows:
        q, g, f = amounts.get(symbol, (Decimal(0), Decimal(0), Decimal(0)))
        amounts[symbol] = q + Decimal(quantity), g + Decimal(gross), f + Decimal(fees)
    mode = CORE_MODES.get(order['core_regime'], '待确认')
    sources = {row[5] for row in rows}
    title = '定投和分红再投' if len(sources) > 1 else '分红再投' if sources == {'DIVIDEND'} else '定投'
    lines = [f'ETF 成交｜{title} · {mode}模式 · {began:%H:%M} ET']
    lines.extend(f'买入 {symbol} ${gross:.2f} · 成交均价 ${gross / quantity:.2f}'
                 for symbol, (quantity, gross, _) in amounts.items())
    lines.append(f'总成本 ${sum(gross + fees for _, gross, fees in amounts.values()):.2f}')
    return [row[0] for row in rows], '\n'.join(lines)


def deliver_fill(path, fill_id, send, *, now=None):
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body, status FROM anchor_fill_outbox WHERE fill_id = ?', (fill_id,)).fetchone()
            if row is None:
                raise ValueError('fill_notification_not_found')
            body, previous = row
            if previous != 'PENDING':
                return previous
            batch = core_fill_batch(db, fill_id, now or datetime.now(timezone.utc))
            if batch == 'WAIT_BATCH':
                return batch
            ids, body = batch if batch else ([fill_id], body)
            db.executemany("UPDATE anchor_fill_outbox SET status = 'SENDING' WHERE fill_id = ?", [(key,) for key in ids])
        state, message_id = 'UNKNOWN', None
        try:
            result = send(body)
            # Match the existing Telegram connector's verified-receipt contract.
            if result.get('state') == 'SENT' and result.get('message_id'):
                state, message_id = 'SENT', str(result['message_id'])
            elif result.get('state') == 'REJECTED':
                state = 'REJECTED'
        except Exception:
            # A request that timed out may already have been delivered.
            pass
        with db:
            db.executemany('UPDATE anchor_fill_outbox SET status = ?, message_id = ? WHERE fill_id = ?',
                           [(state, message_id, key) for key in ids])
        return state


def deliver_pending_fills(path, send):
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_fill_outbox' AND type='table'").fetchone():
            return []
        pending = db.execute("SELECT fill_id FROM anchor_fill_outbox WHERE status='PENDING' ORDER BY rowid").fetchall()
    return [deliver_fill(path, fill_id, send) for (fill_id,) in pending]


def queue_manual_fills(path, orders, *, options=False, since):
    from paper_forward import ET, shares, timestamp

    pending = []
    for order in orders:
        if order.get('agent_initiated') is not False:
            continue
        legs = (order.get('legs') or []) if options else [order]
        multiplier = shares(order['trade_value_multiplier']) if options else 1
        for leg in legs:
            side = {'buy': '买入', 'sell': '卖出'}[leg['side']]
            symbol = (f"{order['chain_symbol']} {leg['expiration_date']} "
                      f"{leg['strike_price']} {leg['option_type'].upper()}") if options else order['symbol']
            for fill in leg.get('executions') or ():
                at = timestamp(fill['timestamp'])
                if at < since:
                    continue
                quantity, price = shares(fill['quantity']), shares(fill['price'])
                amount = quantity * price * multiplier
                key = ('option:' if options else 'equity:') + fill['id']
                body = (f'手动成交｜{side} {symbol} ${amount:.2f}\n'
                        f'{quantity:f}{" 张" if options else " 股"} · 成交价 ${price:.2f}'
                        f' · {at.astimezone(ET):%m-%d %H:%M:%S} ET')
                if leg['side'] == 'sell':
                    body += '\n盈亏待核实'
                pending.append((key, body))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS anchor_fill_outbox (
            fill_id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT NOT NULL, message_id TEXT
        )""")
        db.executemany("""INSERT INTO anchor_fill_outbox VALUES (?, ?, 'PENDING', NULL)
                          ON CONFLICT(fill_id) DO NOTHING""", pending)


def poll_manual_fills(broker, path, since):
    from hashlib import sha256
    from etf.recovery import retry_read

    def read_account():
        accounts = broker.call('get_accounts', {})['data']['accounts']
        matches = [a for a in accounts if a['state'] == 'active' and a['agentic_allowed'] is True
                   and sha256(str(a['account_number']).encode()).hexdigest() == broker.expected_account_hash]
        if len(matches) != 1:
            raise ValueError('manual_notification_account_unverified')
        broker.account = matches[0]['account_number']

    retry_read(read_account, reconnect=broker.adapter.reconnect_read)
    status = {}
    for options, tool in ((False, 'get_equity_orders'), (True, 'get_option_orders')):
        try:
            read = getattr(broker, 'recent_collection', broker.collection)
            orders = retry_read(lambda: read(tool, 'orders'),
                                reconnect=broker.adapter.reconnect_read)
            queue_manual_fills(path, orders, options=options, since=since)
            status[tool] = 'OK'
        except Exception as exc:
            status[tool] = type(exc).__name__
    if path.exists():
        deliver_pending_fills(path, bind_telegram_sender(broker))
    return status
