"""Apply reconciled fills to the two sleeves before planning another order."""
from collections import defaultdict
from decimal import Decimal, ROUND_UP
import json

from etf.calendar import settlement_day

from cash_flow import allocate_cash_events
from cash_receipts import opening_month
from monthly_sweep import sweep_credits
from paper_forward import CORE, ET, L2R_SYMBOLS, authorize_equity_side, cents, shares, timestamp


def owner_cash_credits(db, since, now):
    """Apply audited owner assignments at their effective time, before any subsequent fills."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_owner_cash_allocations'").fetchone():
        return []
    rows = db.execute('''SELECT a.at, a.book, a.amount_cents, m.recorded_at, m.positions_json, m.cash_json, m.fill_ids_json
        FROM anchor_owner_cash_allocations a LEFT JOIN anchor_manual_adjustments m ON m.seq=a.manual_adjustment_seq''')
    credits = []
    for at, book, amount, recorded, positions, cash, fill_ids in rows:
        stamp = timestamp(at)
        if (book not in ('CORE', 'QUANT') or not cents(amount) or not recorded or stamp != timestamp(recorded)
                or json.loads(positions) or json.loads(fill_ids) or json.loads(cash) != {book: amount}):
            raise ValueError('invalid_owner_cash_assignment')
        if since < stamp <= now:
            value = Decimal(amount)/100
            credits.append((stamp, value if book == 'CORE' else Decimal(0),
                            value if book == 'QUANT' else Decimal(0), 'OWNER_ASSIGNMENT'))
    return credits


def debit_sale_credit(pending, amount, day, spent, authorization):
    """Consume only the unsettled proceeds identified by a frozen buy approval."""
    if authorization.get('regime') != 'STRONG_BULL' or authorization.get('session') != day:
        raise ValueError('same_day_credit_not_authorized')
    related = {row['fill_id']: row for row in pending if row['session'] == day and row['book'] == 'QUANT'}
    ids = authorization['sale_ids']
    if not ids or len(set(ids)) != len(ids) or set(ids) - related.keys():
        raise ValueError('unverified_sale_credit_sources')
    selected = [related[i] for i in ids]
    remaining = sum((min(row['remaining'], row['net'] / 4 - spent.get(row['fill_id'], 0)) for row in selected), Decimal(0))
    if amount > min(remaining, shares(authorization['broker_credit'])):
        raise ValueError('sale_credit_exceeds_verified_limit')
    for row in selected:
        fill_id = row['fill_id']
        used = min(amount, row['remaining'], row['net'] / 4 - spent.get(fill_id, 0))
        row['remaining'] -= used
        spent[fill_id] = spent.get(fill_id, Decimal(0)) + used
        amount -= used


def rollforward(connection, opening, now, *, cash_events=None, regimes=None):
    """Rebuild from the sealed opening and the native order journal; read only."""
    fresh_day = now.astimezone(ET).date().isoformat()
    books = opening['opening_snapshot']['books']
    cash = {book: Decimal(row['cash_cents']) / 100 for book, row in books.items()}
    positions = {book: {symbol: shares(q) for symbol, q in row['positions'].items()} for book, row in books.items()}
    if any(positions['QUANT'].values()):
        raise ValueError('opening_quant_cost_basis_required')
    quant_cost = defaultdict(Decimal)
    pending = []
    credit_spent = {}
    order_credit_spent = defaultdict(Decimal)
    applied = []
    sql = '''SELECT f.id,i.symbol,i.side,i.plan,f.quantity,f.gross,f.fees,f.executed_at,i.id
             FROM etf_fills f JOIN etf_intents i ON i.id=f.intent_id
             JOIN native_intents n ON n.ref=i.id ORDER BY f.executed_at,f.id'''
    base_time = timestamp(opening['opening_snapshot']['asof'])
    journal_exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='etf_fills' AND type='table'").fetchone()
    fills = connection.execute(sql).fetchall() if journal_exists else ()
    first_month = base_time.astimezone(ET).strftime('%Y-%m')
    seed = opening_month(connection, opening['account_hash'], first_month)
    if 'deposit' in opening and seed is None and any(event['kind'] == 'DEPOSIT'
            and base_time < timestamp(event['received_at']) <= now
            and timestamp(event['received_at']).astimezone(ET).strftime('%Y-%m') == first_month
            for event in cash_events or ()):
        raise ValueError('cutover_month_ordinary_deposits_require_reconciliation')
    # 2026-12-09: L2R fills (plan tag 'l2r') are CORE lots; their dividends go to the core dividend pool.
    l2r_symbols = {f[1] for f in fills if f[1] in L2R_SYMBOLS and json.loads(f[3]).get('l2r')}
    flows = allocate_cash_events(cash_events, since=base_time, now=now, regimes=regimes or {},
                                 quant_symbols={f[1] for f in fills if f[1] not in CORE} - l2r_symbols, tagged=True,
                                 opening_month=seed, core_symbols=CORE | l2r_symbols)
    sweeps = sweep_credits(connection)
    credits = iter(sorted(flows + owner_cash_credits(connection, base_time, now)
                          + [(*item, 'SWEEP') for item in sweeps if base_time < item[0] <= now]))
    core_dividend = Decimal(0)
    l2r_pool = Decimal(0)
    credit = next(credits, None)
    for fid, symbol, side, raw_plan, raw_qty, gross, fees, at, intent_id in fills:
        stamp = timestamp(at)
        if not base_time <= stamp <= now:
            raise ValueError('fill_outside_book_history')
        while credit and credit[0] <= stamp:
            cash['CORE'] += credit[1]
            cash['QUANT'] += credit[2]
            if credit[3] == 'DIVIDEND':
                core_dividend += credit[1]
            if min(cash.values()) < 0:
                raise ValueError('sweep_exceeds_quant_settled_cash')
            credit = next(credits, None)
        when = stamp.astimezone(ET).date().isoformat()
        plan = json.loads(raw_plan)
        book = plan['book']
        tag = plan.get('l2r')
        authorize_equity_side(symbol, side, core_sell_ok=tag == 'up')
        if book != ('CORE' if symbol in CORE or (tag and symbol in L2R_SYMBOLS) else 'QUANT'):
            raise ValueError('fill_sleeve_mismatch')
        for sale in pending[:]:
            if sale['release'] <= when:
                cash[sale['book']] += sale['remaining']
                pending.remove(sale)
        qty, value, fee = shares(raw_qty), shares(gross), shares(fees)
        prior = positions[book].get(symbol, Decimal(0))
        if side == 'BUY':
            paid = value + fee
            if book == 'CORE' and plan.get('core_source') == 'DIVIDEND':
                core_dividend -= paid
                if core_dividend < 0:
                    raise ValueError('dividend_fill_exceeds_dividend_cash')
            elif book == 'CORE' and plan.get('core_source') == 'L2R':
                # Spends the L2R pool; a few cents of fill drift may come from ordinary core cash.
                if paid > cash[book] - core_dividend - Decimal('0.25'):
                    raise ValueError('core_fill_exceeds_scheduled_cash')
                l2r_pool = max(Decimal(0), l2r_pool - paid)
            elif book == 'CORE' and paid > cash[book] - core_dividend - l2r_pool - Decimal('0.25'):
                raise ValueError('core_fill_exceeds_scheduled_cash')
            if paid > cash[book]:
                proof = plan.get('t0_authorization')
                if book != 'QUANT' or not proof:
                    raise ValueError('fill_requires_unverified_or_cross_sleeve_cash')
                missing = paid - cash[book]
                bound = shares(proof['broker_credit']) - order_credit_spent[intent_id]
                debit_sale_credit(pending, missing, when, credit_spent, dict(proof, broker_credit=str(max(Decimal(0), bound))))
                order_credit_spent[intent_id] += missing
            cash[book] = max(Decimal(0), cash[book] - paid)
            positions[book][symbol] = prior + qty
            if book == 'QUANT':
                quant_cost[symbol] += paid
        else:
            # 2026-12-09: an L2R core sale may include shares the user bought by hand (added later by the overlay),
            # so the agent-only position may go below zero here; the overlay must bring it back to the broker's count.
            if (qty > prior and not (tag and book == 'CORE')) or fee > value:
                raise ValueError('fill_exceeds_position_or_sale_proceeds')
            if book == 'QUANT':
                quant_cost[symbol] *= (prior - qty) / prior
            positions[book][symbol] = prior - qty
            if tag and book == 'CORE':
                # L2R sales are reused at once (limited-margin instant buying power, the user's 即卖即用 rule).
                cash[book] += value - fee
                if tag in ('switch', 'up'):
                    l2r_pool += value - fee
            else:
                pending.append(dict(fill_id=fid, session=when, release=settlement_day(at), book=book,
                                    net=value-fee, remaining=value-fee))
        applied.append(fid)
    while credit:
        cash['CORE'] += credit[1]
        cash['QUANT'] += credit[2]
        if credit[3] == 'DIVIDEND':
            core_dividend += credit[1]
        if min(cash.values()) < 0:
            raise ValueError('sweep_exceeds_quant_settled_cash')
        credit = next(credits, None)
    for sale in pending:
        if sale['release'] <= fresh_day:
            cash[sale['book']] += sale['remaining']
    extra = dict(l2r_pool_cents=int(l2r_pool * 100)) if l2r_symbols or any(
        json.loads(f[3]).get('l2r') for f in fills) else {}
    return dict(**extra, as_of=now.isoformat(), account_hash=opening['account_hash'], applied_fill_ids=applied,
                cash_cents={book: int(amount * 100) for book, amount in cash.items()},
                core_dividend_cents=int(core_dividend * 100),
                positions={book: {s: str(q) for s, q in lot.items() if q} for book, lot in positions.items()},
                quant_basis={s: str(quant_cost[s] / q) for s, q in positions['QUANT'].items() if q},
                unsettled_sale_cash_cents=int(sum(sale['remaining'] for sale in pending if sale['release'] > fresh_day) * 100),
                in_transit_cents=-int(sum(core + quant for stamp,core,quant in sweeps if base_time < stamp <= now)*100),
                same_day_quant_sales=[dict(fill_id=sale['fill_id'], book=sale['book'], session=sale['session'],
                                          status='FILLED_UNSETTLED', net_cents=int(sale['net']*100),
                                          remaining_cents=int(sale['remaining']*100),
                                          spent_cents=int((credit_spent.get(sale['fill_id'], Decimal(0))*100)
                                                          .to_integral_value(rounding=ROUND_UP)))
                                      for sale in pending if sale['release'] > fresh_day
                                      and sale['session'] == fresh_day and sale['book'] == 'QUANT'])
