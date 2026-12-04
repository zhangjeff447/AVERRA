"""Attribute the user's own (non-Agent) trades in the shared account without touching QUANT.

Rules
-----
* Only fills on broker orders with ``agent_initiated is False`` count as manual, and never an
  order whose ref_id / broker id belongs to Anchor's own native_intents journal.
* A manual equity fill of a CORE symbol (VOO/SMH/QQQ) belongs to CORE; any other symbol
  belongs to a separate OUTSIDE book that neither planner trades.
* Every share gap between broker and ledger must equal the net quantity of unfolded manual
  fills of that symbol; otherwise the gap is unexplained (split, transfer, bug) and blocks.
* A cash shortfall is absorbed by CORE cash first and then by OUTSIDE (which may go negative);
  QUANT cash is never reduced, and broker settled cash still caps every buy. The shortfall
  must be explained by manual fills or held long options.
* An OUTSIDE debt is repaid from CORE cash as soon as CORE has any (deposits included), so
  core buys can never spend money that belongs to QUANT.
* Dividends on symbols only the user ever held go to OUTSIDE (repaying debt) and then CORE.
* Manual sales may reduce OUTSIDE, then CORE; they may never reach QUANT shares.
* At close the day's attribution is appended to ``anchor_manual_adjustments`` with the fill
  ids it consumed, so the next session starts reconciled and the same fill is never reused.
"""
from decimal import Decimal
import json

from paper_forward import CORE, shares, timestamp

TABLE = 'anchor_manual_adjustments'
TOLERANCE_CENTS = 100


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type='table'", (name,)).fetchone()


def folded(db, at):
    """Persisted CORE/OUTSIDE deltas, the fill ids already attributed, and every OUTSIDE symbol."""
    positions = {'CORE': {}, 'OUTSIDE': {}}
    cash = {'CORE': 0, 'OUTSIDE': 0}
    ids, outside_symbols = set(), set()
    if not _exists(db, TABLE):
        return positions, cash, ids, outside_symbols
    owner_rows = ''
    if _exists(db, 'anchor_owner_cash_allocations'):
        owner_rows = ' WHERE seq NOT IN (SELECT manual_adjustment_seq FROM anchor_owner_cash_allocations)'
    rows = db.execute(f'SELECT recorded_at,positions_json,cash_json,fill_ids_json FROM {TABLE}{owner_rows} ORDER BY seq').fetchall()
    for recorded_at, raw_positions, raw_cash, raw_ids in rows:
        if timestamp(recorded_at) > at:
            continue
        for book, deltas in json.loads(raw_positions).items():
            for symbol, quantity in deltas.items():
                positions[book][symbol] = positions[book].get(symbol, Decimal(0)) + Decimal(str(quantity))
                if book == 'OUTSIDE':
                    outside_symbols.add(symbol)
        for book, amount in json.loads(raw_cash).items():
            cash[book] += int(amount)
        ids.update(json.loads(raw_ids))
    return positions, cash, ids, outside_symbols


def _own_orders(db):
    if not _exists(db, 'native_intents'):
        return set(), set()
    rows = db.execute('SELECT ref, broker_id FROM native_intents').fetchall()
    return {ref for ref, _ in rows}, {broker for _, broker in rows if broker}


def _quant_symbols(db):
    if not all(_exists(db, t) for t in ('etf_fills', 'etf_intents', 'native_intents')):
        return set()
    return {s for (s,) in db.execute('''SELECT DISTINCT i.symbol FROM etf_fills f
        JOIN etf_intents i ON i.id=f.intent_id JOIN native_intents n ON n.ref=i.id''')} - CORE


def split_outside_dividends(db, events, since, at):
    """Remove dividends of user-only symbols from the sleeve cash flow; return their cents."""
    _, _, _, symbols = folded(db, at)
    outside = symbols - _quant_symbols(db) - CORE
    kept, paid = [], {}
    for event in events or ():
        if (event.get('kind') == 'DIVIDEND' and event.get('symbol') in outside
                and event.get('source') == 'broker' and event.get('status') == 'completed'
                and event.get('currency', 'USD') == 'USD'):
            when = timestamp(event['received_at'])
            if since < when <= at:
                paid[str(event.get('id'))] = int(shares(event['net_amount']) * 100)
            continue
        kept.append(event)
    return kept, sum(paid.values())


def manual_fills(snapshot, since, exclude, own_refs=(), own_ids=()):
    """Unfolded manual fills after ``since`` with their signed share and cash effects."""
    fills = []
    for kind, orders in (('equity', snapshot.get('orders') or ()), ('option', snapshot.get('option_orders') or ())):
        for order in orders:
            if order.get('agent_initiated') is not False:
                continue
            if order.get('ref_id') in own_refs or order.get('id') in own_ids:
                continue
            order_when = order.get('last_transaction_at') or order.get('updated_at')
            if order_when and timestamp(order_when) <= since:
                continue
            legs = (order.get('legs') or []) if kind == 'option' else [order]
            multiplier = Decimal(str(order.get('trade_value_multiplier') or '100')) if kind == 'option' else Decimal(1)
            for leg in legs:
                for fill in leg.get('executions') or ():
                    fill_id, when = fill.get('id'), fill.get('timestamp') or fill.get('updated_at') or order_when
                    if not fill_id or not when:
                        raise ValueError('manual_fill_unexplained')
                    key = f'{kind}:{fill_id}'
                    if key in exclude or timestamp(when) <= since:
                        continue
                    side = leg.get('side')
                    if side not in ('buy', 'sell'):
                        raise ValueError('manual_fill_unexplained')
                    quantity, price = shares(fill['quantity']), shares(fill['price'])
                    sign = 1 if side == 'buy' else -1
                    fills.append(dict(id=key, kind=kind, symbol=order.get('symbol') if kind == 'equity' else None,
                                      shares=sign * quantity if kind == 'equity' else Decimal(0),
                                      cash_cents=int((-sign * quantity * price * multiplier * 100).to_integral_value())))
    return fills


def overlay(books, snapshot, at, db, opening, *, outside_dividend_cents=0):
    """Apply folded adjustments, then attribute today's manual activity; mutate and return books."""
    positions, cash, ids, _ = folded(db, at)
    core = books['positions']['CORE']
    for symbol, delta in positions['CORE'].items():
        value = Decimal(str(core.get(symbol, '0'))) + delta
        if value < 0:
            raise ValueError('manual_adjustment_invalid')
        if value:
            core[symbol] = str(value)
        else:
            core.pop(symbol, None)
    books['cash_cents']['CORE'] += cash['CORE']
    outside = {s: q for s, q in positions['OUTSIDE'].items() if q}
    outside_cash = cash['OUTSIDE']
    # Dividends on user-only shares: repay OUTSIDE first, the rest is the user's core cash.
    repay = min(outside_dividend_cents, -outside_cash)
    outside_cash += repay
    books['cash_cents']['CORE'] += outside_dividend_cents - repay
    if any(q < 0 for q in outside.values()) or books['cash_cents']['CORE'] < 0 or outside_cash > 0:
        raise ValueError('manual_adjustment_invalid')

    own_refs, own_ids = _own_orders(db)
    fills = manual_fills(snapshot, timestamp(opening['opening_snapshot']['asof']), ids, own_refs, own_ids)
    expected = {}
    for fill in fills:
        if fill['kind'] == 'equity':
            expected[fill['symbol']] = expected.get(fill['symbol'], Decimal(0)) + fill['shares']
    native = {s: shares(row['quantity']) for s, row in snapshot['positions'].items()}
    quant = {s: shares(q) for s, q in books['positions']['QUANT'].items()}
    today = {'CORE': {}, 'OUTSIDE': {}}
    for symbol in set(native) | set(quant) | set(core) | set(outside) | set(expected):
        local = quant.get(symbol, 0) + shares(core.get(symbol, '0')) + outside.get(symbol, 0)
        gap = native.get(symbol, Decimal(0)) - local
        if gap != expected.get(symbol, Decimal(0)):
            raise ValueError('sleeve_positions_unreconciled')
        if not gap:
            continue
        if gap > 0:
            today['CORE' if symbol in CORE else 'OUTSIDE'][symbol] = gap
        else:
            take = min(-gap, outside.get(symbol, Decimal(0)))
            if take:
                today['OUTSIDE'][symbol] = -take
            rest = -gap - take
            if rest:
                if symbol not in CORE or rest > shares(core.get(symbol, '0')):
                    raise ValueError('sleeve_positions_unreconciled')
                today['CORE'][symbol] = -rest
    for symbol, delta in today['CORE'].items():
        value = shares(core.get(symbol, '0')) + delta
        if value:
            core[symbol] = str(value)
        else:
            core.pop(symbol, None)
    for symbol, delta in today['OUTSIDE'].items():
        outside[symbol] = outside.get(symbol, Decimal(0)) + delta
    outside = {s: q for s, q in outside.items() if q}

    local_cents = (sum(books['cash_cents'].values()) + outside_cash
                   + books['unsettled_sale_cash_cents'] + books['in_transit_cents'])
    difference = int(Decimal(snapshot['funds']['cash']) * 100) - local_cents
    flow = sum(f['cash_cents'] for f in fills)
    held_options = Decimal(str(snapshot['funds'].get('outside_value') or '0')) > 0
    cash_today = {'CORE': 0, 'OUTSIDE': 0}
    if difference < -1:
        # A shortfall must be no larger than the manual cash outflow (plus fees), or an open option.
        if not fills and not held_options:
            raise ValueError('cash_flow_requires_reconciliation')
        if not held_options and difference < flow - TOLERANCE_CENTS:
            raise ValueError('cash_flow_requires_reconciliation')
        shortfall = -difference
        take = min(shortfall, books['cash_cents']['CORE'])
        cash_today['CORE'] = -take
        cash_today['OUTSIDE'] = -(shortfall - take)
        difference = 0
    books['cash_cents']['CORE'] += cash_today['CORE']
    outside_cash += cash_today['OUTSIDE']
    # Any remaining OUTSIDE debt is carried by CORE as soon as it has cash, never by QUANT.
    carried = min(-outside_cash, books['cash_cents']['CORE'])
    books['cash_cents']['CORE'] -= carried
    outside_cash += carried
    # The dividend pool is part of CORE cash and cannot exceed what CORE can still spend.
    if 'core_dividend_cents' in books:
        books['core_dividend_cents'] = min(books['core_dividend_cents'], max(0, books['cash_cents']['CORE'] - 25))
    # Positive cash explained by manual proceeds is folded at close; it stays isolated until then.
    explained = max(0, min(difference, max(flow, 0) + TOLERANCE_CENTS)) if fills and difference > 1 else 0
    books['outside_positions'] = {s: str(q) for s, q in outside.items()}
    books['outside_cash_cents'] = outside_cash
    books['manual_overlay'] = dict(fill_ids=sorted(f['id'] for f in fills),
                                   positions={b: {s: str(q) for s, q in d.items()} for b, d in today.items() if d},
                                   cash_cents={b: v for b, v in cash_today.items() if v},
                                   explained_increase_cents=explained) if fills or any(cash_today.values()) else None
    return books, difference


def fold(db, session, recorded_at, books):
    """Persist the close attribution once; returns the stored row or None."""
    manual = books.get('manual_overlay')
    if not manual or not manual['fill_ids'] and not manual['cash_cents'] and not manual['positions']:
        return None
    cash = dict(manual['cash_cents'])
    increase = min(manual.get('explained_increase_cents', 0), books.get('unallocated_cash_cents', 0))
    if increase:
        repay = min(increase, -books['outside_cash_cents'])
        cash['OUTSIDE'] = cash.get('OUTSIDE', 0) + repay
        cash['CORE'] = cash.get('CORE', 0) + increase - repay
    cash = {book: amount for book, amount in cash.items() if amount}
    row = (session, recorded_at, json.dumps(manual['positions'], sort_keys=True),
           json.dumps(cash, sort_keys=True), json.dumps(manual['fill_ids']))
    with db:
        db.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE} (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, recorded_at TEXT NOT NULL,
            positions_json TEXT NOT NULL, cash_json TEXT NOT NULL, fill_ids_json TEXT NOT NULL)''')
        db.execute(f'INSERT INTO {TABLE} (session,recorded_at,positions_json,cash_json,fill_ids_json) VALUES (?,?,?,?,?)', row)
    return dict(session=session, positions=manual['positions'], cash_cents=cash, fill_ids=manual['fill_ids'],
                folded_increase_cents=increase)
