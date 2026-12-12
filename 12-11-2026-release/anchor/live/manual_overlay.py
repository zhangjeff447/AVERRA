"""Attribute the user's own (non-Agent) trades in the shared account; QUANT carries only the user's options.

Rules
-----
* Only fills on broker orders with ``agent_initiated is False`` count as manual, and never an
  order whose ref_id / broker id belongs to Anchor's own native_intents journal.
* A manual equity fill of a CORE symbol (VOO/SMH/QQQ) belongs to CORE; any other symbol
  belongs to a separate OUTSIDE book that neither planner trades.
* Every share gap between broker and ledger must equal the net quantity of unfolded manual
  fills of that symbol; otherwise the gap is unexplained (split, transfer, bug) and blocks.
* 2026-12-09 (user: "期权得盈亏都归量化"): the user's own option trades belong to QUANT. On a day with
  option activity (fills or a held long option) and no manual equity fill, the whole cash gap is the
  options'; on a mixed day only the option fills' own cash is. An option shortfall (premium held,
  or a realized loss) is paid by QUANT cash down to zero; only what QUANT cannot pay falls to CORE
  and then OUTSIDE. An option gain stays isolated until close and is then credited to QUANT through
  an audited owner-style allocation (AUTO-OPTION-PNL-QUANT-*), which the ledger replay applies.
* Any other cash shortfall is absorbed by CORE cash first and then by OUTSIDE (which may go negative),
  and broker settled cash still caps every buy. The shortfall must be explained by manual fills or
  held long options.
* An OUTSIDE debt is repaid from CORE cash as soon as CORE has any (deposits included), so
  core buys can never spend money that belongs to QUANT.
* Dividends on symbols only the user ever held go to OUTSIDE (repaying debt) and then CORE.
* Manual sales may reduce OUTSIDE, then CORE; they may never reach QUANT shares.
* At close the day's attribution is appended to ``anchor_manual_adjustments`` with the fill
  ids it consumed, so the next session starts reconciled and the same fill is never reused.
"""
from decimal import Decimal
import json

from paper_forward import CORE, L2R_SYMBOLS, shares, timestamp

TABLE = 'anchor_manual_adjustments'
TOLERANCE_CENTS = 100


def _signed(value):
    """A CORE quantity that may be below zero only between the agent-only rebuild and this overlay (2026-12-09 L2R)."""
    num = Decimal(str(value))
    if not num.is_finite():
        raise ValueError('invalid_shares')
    return num


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type='table'", (name,)).fetchone()


def folded(db, at):
    """Persisted CORE/OUTSIDE deltas (and QUANT option debits), the fill ids already attributed, and every OUTSIDE symbol."""
    positions = {'CORE': {}, 'OUTSIDE': {}}
    cash = {'CORE': 0, 'OUTSIDE': 0, 'QUANT': 0}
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
    books['cash_cents']['QUANT'] += cash['QUANT']
    outside = {s: q for s, q in positions['OUTSIDE'].items() if q}
    outside_cash = cash['OUTSIDE']
    # Dividends on user-only shares: repay OUTSIDE first, the rest is the user's core cash.
    repay = min(outside_dividend_cents, -outside_cash)
    outside_cash += repay
    books['cash_cents']['CORE'] += outside_dividend_cents - repay
    if (any(q < 0 for q in outside.values()) or books['cash_cents']['CORE'] < 0 or outside_cash > 0
            or cash['QUANT'] > 0 or books['cash_cents']['QUANT'] < 0):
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
    # 2026-12-09: the user's own sale of an L2R symbol the CORE book holds may reduce CORE after OUTSIDE (like a core ETF).
    core_like = CORE | {s for s in L2R_SYMBOLS if _signed(core.get(s, '0')) > 0}
    for symbol in set(native) | set(quant) | set(core) | set(outside) | set(expected):
        local = quant.get(symbol, 0) + _signed(core.get(symbol, '0')) + outside.get(symbol, 0)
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
                if symbol not in core_like or rest > _signed(core.get(symbol, '0')):
                    raise ValueError('sleeve_positions_unreconciled')
                today['CORE'][symbol] = -rest
    for symbol, delta in today['CORE'].items():
        value = _signed(core.get(symbol, '0')) + delta
        if value:
            core[symbol] = str(value)
        else:
            core.pop(symbol, None)
    for symbol, delta in today['OUTSIDE'].items():
        outside[symbol] = outside.get(symbol, Decimal(0)) + delta
    outside = {s: q for s, q in outside.items() if q}
    if any(_signed(q) < 0 for q in core.values()):
        raise ValueError('sleeve_positions_unreconciled')

    local_cents = (sum(books['cash_cents'].values()) + outside_cash
                   + books['unsettled_sale_cash_cents'] + books['in_transit_cents'])
    difference = int(Decimal(snapshot['funds']['cash']) * 100) - local_cents
    flow = sum(f['cash_cents'] for f in fills)
    held_options = Decimal(str(snapshot['funds'].get('outside_value') or '0')) > 0
    if difference < -1:
        # A shortfall must be no larger than the manual cash outflow (plus fees), or an open option.
        if not fills and not held_options:
            raise ValueError('cash_flow_requires_reconciliation')
        if not held_options and difference < flow - TOLERANCE_CENTS:
            raise ValueError('cash_flow_requires_reconciliation')
    # 2026-12-09 (user: "期权得盈亏都归量化"): split off the options' share of the gap; it is QUANT's.
    options = [f for f in fills if f['kind'] == 'option']
    equity = [f for f in fills if f['kind'] == 'equity']
    option_flow = sum(f['cash_cents'] for f in options)
    if equity:
        option_gap = option_flow
    else:
        option_gap = difference if options or held_options else 0
    rest = difference - option_gap
    cash_today = {'CORE': 0, 'OUTSIDE': 0, 'QUANT': 0}
    option_increase = 0
    if option_gap < -1:
        pay = min(-option_gap, max(0, books['cash_cents']['QUANT']))
        cash_today['QUANT'] = -pay
        rest -= -option_gap - pay              # what QUANT cannot pay falls to CORE, then OUTSIDE
    elif option_gap > 1:
        option_increase = min(option_gap, max(option_flow, 0) + TOLERANCE_CENTS) if options else 0
        rest += option_gap - option_increase   # beyond the options' own proceeds it stays unexplained
    else:
        rest += option_gap
    if rest < -1:
        shortfall = -rest
        take = min(shortfall, books['cash_cents']['CORE'])
        cash_today['CORE'] = -take
        cash_today['OUTSIDE'] = -(shortfall - take)
        rest = 0
    books['cash_cents']['QUANT'] += cash_today['QUANT']
    books['cash_cents']['CORE'] += cash_today['CORE']
    outside_cash += cash_today['OUTSIDE']
    # Any remaining OUTSIDE debt is carried by CORE as soon as it has cash, never by QUANT.
    carried = min(-outside_cash, books['cash_cents']['CORE'])
    books['cash_cents']['CORE'] -= carried
    outside_cash += carried
    # The dividend pool is part of CORE cash and cannot exceed what CORE can still spend.
    if 'core_dividend_cents' in books:
        books['core_dividend_cents'] = min(books['core_dividend_cents'], max(0, books['cash_cents']['CORE'] - 25))
    # 2026-12-09: the L2R pool is also part of CORE cash (key present only once L2R has traded).
    if 'l2r_pool_cents' in books:
        books['l2r_pool_cents'] = min(books['l2r_pool_cents'],
                                      max(0, books['cash_cents']['CORE'] - 25 - books.get('core_dividend_cents', 0)))
    # Positive cash explained by manual proceeds is folded at close; it stays isolated until then.
    explained = max(0, min(rest, max(flow - option_flow, 0) + TOLERANCE_CENTS)) if equity and rest > 1 else 0
    books['outside_positions'] = {s: str(q) for s, q in outside.items()}
    books['outside_cash_cents'] = outside_cash
    manual = dict(fill_ids=sorted(f['id'] for f in fills),
                  positions={b: {s: str(q) for s, q in d.items()} for b, d in today.items() if d},
                  cash_cents={b: v for b, v in cash_today.items() if v},
                  explained_increase_cents=explained) if fills or any(cash_today.values()) else None
    if manual and option_increase:
        manual['option_increase_cents'] = option_increase
    books['manual_overlay'] = manual
    return books, rest + option_increase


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
    option = max(0, min(manual.get('option_increase_cents', 0), books.get('unallocated_cash_cents', 0) - increase))
    cash = {book: amount for book, amount in cash.items() if amount}
    row = (session, recorded_at, json.dumps(manual['positions'], sort_keys=True),
           json.dumps(cash, sort_keys=True), json.dumps(manual['fill_ids']))
    with db:
        db.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE} (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, recorded_at TEXT NOT NULL,
            positions_json TEXT NOT NULL, cash_json TEXT NOT NULL, fill_ids_json TEXT NOT NULL)''')
        db.execute(f'INSERT INTO {TABLE} (session,recorded_at,positions_json,cash_json,fill_ids_json) VALUES (?,?,?,?,?)', row)
        if option:
            # 2026-12-09: same shape as the owner's 12-04 / 12-08 option-profit credits (post_confirmed.py).
            db.execute('''CREATE TABLE IF NOT EXISTS anchor_owner_cash_allocations (
                id TEXT PRIMARY KEY, session TEXT NOT NULL, at TEXT NOT NULL, book TEXT NOT NULL,
                amount_cents INTEGER NOT NULL, option_reserve_cents INTEGER NOT NULL,
                manual_adjustment_seq INTEGER NOT NULL UNIQUE)''')
            seq = db.execute(f'INSERT INTO {TABLE} (session,recorded_at,positions_json,cash_json,fill_ids_json) VALUES (?,?,?,?,?)',
                             (session, recorded_at, '{}', json.dumps({'QUANT': option}), '[]')).lastrowid
            db.execute('INSERT INTO anchor_owner_cash_allocations VALUES (?,?,?,?,?,?,?)',
                       (f'AUTO-OPTION-PNL-QUANT-{session}-{seq}', session, recorded_at, 'QUANT', option, 0, seq))
    return dict(session=session, positions=manual['positions'], cash_cents=cash, fill_ids=manual['fill_ids'],
                folded_increase_cents=increase + option, option_to_quant_cents=option)
