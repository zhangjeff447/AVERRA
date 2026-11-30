"""Send one queued fill through the configured Telegram sender, at most once."""
from contextlib import closing
import sqlite3


def bind_telegram_sender(broker):
    from etf.notifications import configure_sender
    from etf.service_reports import send

    configure_sender(broker)
    return lambda text: send(text, broker.adapter)


def deliver_fill(path, fill_id, send):
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body, status FROM anchor_fill_outbox WHERE fill_id = ?', (fill_id,)).fetchone()
            if row is None:
                raise ValueError('fill_notification_not_found')
            body, previous = row
            if previous != 'PENDING':
                return previous
            db.execute("UPDATE anchor_fill_outbox SET status = 'SENDING' WHERE fill_id = ?", (fill_id,))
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
            db.execute('UPDATE anchor_fill_outbox SET status = ?, message_id = ? WHERE fill_id = ?',
                       (state, message_id, fill_id))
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
