"""Run matched local paper order plans against the same fresh broker snapshot.

All amounts are cents. Quotes are needed for checks, never for fabricated fills.
The caller supplies candidate plans and execution observations.
This module has no broker transport or production permissions.
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars

ET = ZoneInfo('America/New_York')
CORE = frozenset(('VOO', 'SMH', 'QQQ'))
# 2026-12-09 L2R（R110/R119）：核心的杠杆附加仓位只用这两只，开关在 l2r-policy.json（见 l2r_sleeve.py）。
L2R_SYMBOLS = frozenset(('TQQQ', 'SGOV'))
# 每年调回 20% 时卖核心 ETF：只有执行器为这一笔当场登记的（代码, 股数）才放行，提交完立即撤销。
CORE_SELL_PERMITS = set()
BOOKS = ('CORE', 'QUANT')
TRACKS = ('bull50_transfer100', 'bull_transfer100')
CORE_MINUTES = frozenset(((10, 5), (12, 30), (15, 30)))
FROZEN_SHA = '3f0d05147fdc2061b1938e759199ad8ad6f49f70ec650ad8e70b813642751868'
MAX_AGE = timedelta(seconds=60)
MANAGER_SHA = '2363a3ae79ec97301e94560d078aed212fcd618ac7d575104cfb7460195fb907'


def timestamp(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError('timezone_required')
    return at


def cents(value):
    if type(value) is not int or value < 0:
        raise ValueError('invalid_cents')
    return value


def shares(value):
    try:
        num = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('invalid_shares') from exc
    if not num.is_finite() or num < 0:
        raise ValueError('invalid_shares')
    return num


def identity(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('missing_unique_id')
    return value


def fresh(at, now):
    if not timedelta(0) <= now - at <= MAX_AGE:
        raise ValueError('stale_or_future_evidence')


def canonical(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def balances(snapshot):
    if set(snapshot['books']) != set(BOOKS):
        raise ValueError('missing_sleeve')
    total = sum(cents(b['cash_cents']) for b in snapshot['books'].values())
    if total != cents(snapshot['settled_own_cash_cents']):
        raise ValueError('opening_cash_mismatch')
    reported = {s: shares(q) for s, q in snapshot['broker_positions'].items() if shares(q)}
    by_symbol = defaultdict(Decimal)
    for book, row in snapshot['books'].items():
        for symbol, quantity in row['positions'].items():
            if shares(quantity) and ((symbol in CORE) != (book == 'CORE')):
                raise ValueError('position_in_wrong_sleeve')
            by_symbol[symbol] += shares(quantity)
    if {s: q for s, q in by_symbol.items() if q} != reported:
        raise ValueError('opening_positions_mismatch')
    if snapshot['unresolved_intents'] != []:
        raise ValueError('unresolved_opening_order')


def validate_deposit(event, snapshot, now):
    if 'local_transfer_key' in event:
        field, time_field = 'local_transfer_key', 'verified_completed_at'
        if event.get('source') != 'owner_supplied_robinhood_receipt':
            raise ValueError('manual_transfer_source_unverified')
    else:
        field, time_field = 'broker_transfer_id', 'settled_at'
    transfer = identity(event[field])
    if event['status'] != 'SETTLED' or event['allocation'] != 'QUANT' or cents(event['amount_cents']) != 8638:
        raise ValueError('unverified_deposit_exception')
    settled = timestamp(event[time_field])
    if not now.date() == settled.astimezone(ET).date() or settled > now:
        raise ValueError('deposit_outside_session_date')
    allocations = snapshot['matched_deposits']
    if sum(row.get(field)==transfer for row in allocations)!=1 or allocations.count(
        {field:transfer,'book':'QUANT','amount_cents':8638})!=1:
        raise ValueError('deposit_not_booked_exactly_once')
    # The broker-reconciled opening balance includes the booked transfer.
    # The simulation never credits it a second time.


@dataclass
class Book:
    available: int
    positions: dict[str, Decimal]
    unsettled: int = 0
    reservations: dict[str, int] = field(default_factory=dict)
    sell_reserved: dict[str, Decimal] = field(default_factory=dict)

    @classmethod
    def from_snapshot(cls, data):
        return cls(cents(data['cash_cents']), {s: shares(q) for s, q in data['positions'].items()})

    def reserve(self, order):
        oid, symbol = order['id'], order['symbol']
        if order['side']=='BUY':
            budget = cents(order['budget_cents'])
            if budget < 100 or budget > self.available:
                raise ValueError('buy_exceeds_sleeve_cash_or_minimum')
            self.reservations[oid] = budget
            self.available -= budget
        else:
            qty = shares(order['quantity'])
            held = self.positions.get(symbol, Decimal(0))
            if qty <= 0 or qty + self.sell_reserved.get(symbol, Decimal(0)) > held:
                raise ValueError('sell_exceeds_sleeve_shares')
            self.sell_reserved[symbol] = self.sell_reserved.get(symbol, Decimal(0)) + qty

    def fill(self, order, execution, sold):
        oid, symbol = order['id'], order['symbol']
        qty = shares(execution['quantity'])
        notional, fee = cents(execution['gross_cents']), cents(execution['fee_cents'])
        if not qty or not notional:
            raise ValueError('zero_fill')
        if order['side']=='BUY':
            spent = notional + fee
            if spent > self.reservations[oid]:
                raise ValueError('fill_exceeds_reserved_cash')
            self.reservations[oid] -= spent
            self.positions[symbol] = self.positions.get(symbol, Decimal(0)) + qty
        else:
            sold[oid] += qty
            if sold[oid] > shares(order['quantity']) or fee > notional:
                raise ValueError('sell_fill_exceeds_reservation')
            self.positions[symbol] -= qty
            self.sell_reserved[symbol] -= qty
            self.unsettled += notional - fee

    def result(self):
        return dict(available_cents=self.available,
                    reserved_cents=sum(self.reservations.values()),
                    unsettled_cents=self.unsettled,
                    positions={s:str(q) for s,q in sorted(self.positions.items()) if q})


def transfer_rule():
    manager = Path(__file__).resolve().parent.parent / 'quant-anchor-cutover-20261123/frozen/manager.py'
    data = manager.read_bytes()
    if sha256(data).hexdigest()!=MANAGER_SHA:
        raise ValueError('frozen_manager_mismatch')
    namespace={}
    exec(compile(data,str(manager),'exec'),namespace)
    return namespace['transfer_amount']


def authorize_equity_side(symbol, side, *, core_sell_ok=False):
    """Account permission. Signal and sleeve checks are separate.

    2026-12-09: core ETFs stay buy-only, except an L2R yearly rebalance sale the caller has verified (core_sell_ok)."""
    identity(symbol)
    if side not in ('BUY', 'SELL'):
        raise ValueError('invalid_order_side')
    if symbol.strip().upper() in CORE and side == 'SELL' and core_sell_ok is not True:
        raise ValueError('core_order_policy')


def authorize_order(order, universe, quotes, now):
    symbol, book, side = (order[k] for k in ('symbol', 'book', 'side'))
    authorize_equity_side(symbol, side)
    if symbol != symbol.strip().upper() or book not in BOOKS:
        raise ValueError('invalid_order')
    if book == 'CORE':
        if symbol not in CORE or side != 'BUY' or (now.hour, now.minute) not in CORE_MINUTES:
            raise ValueError('core_order_policy')
    elif symbol in CORE or (side == 'BUY' and symbol not in universe):
        raise ValueError('quant_symbol_not_eligible')
    quote = quotes[symbol]
    fresh(timestamp(quote['at']), now)
    bid, ask = shares(quote['bid']), shares(quote['ask'])
    if not 0 < bid <= ask:
        raise ValueError('bad_quote')


def paper_track(name, plan, snapshot, universe, quotes, now, sweep_cap):
    if cents(plan.get('t0_credit_cents',0)):
        raise ValueError('t0_requires_verified_execution_ledger')
    books = {s: Book.from_snapshot(snapshot['books'][s]) for s in BOOKS}
    orders = {}
    for order in plan['orders']:
        key = identity(order['id'])
        if key in orders:
            raise ValueError('duplicate_order')
        authorize_order(order, universe, quotes, now)
        books[order['book']].reserve(order)
        orders[key]=order

    ids={}
    sold=defaultdict(Decimal)
    for execution in plan['fills']:
        key=identity(execution['fill_id'])
        if key in ids:
            if ids[key]!=execution:
                raise ValueError('conflicting_duplicate_fill')
            continue
        if execution['kind']!='PAPER':
            raise ValueError('unexpected_broker_fill')
        identity(execution['order_id'])
        at=timestamp(execution['at'])
        fresh(at,now)
        order=orders[execution['order_id']]
        if at<timestamp(quotes[order['symbol']]['at']):
            raise ValueError('fill_before_quote')
        ids[key]=execution
        books[order['book']].fill(order,execution,sold)

    moved = 0
    if transfer := plan.get('internal_transfer'):
        transfer_id = identity(transfer['transfer_id'])
        if transfer_id in snapshot['applied_internal_transfer_ids']:
            raise ValueError('duplicate_internal_transfer')
        if not snapshot['first_regular_monthly_installment'] or transfer['from']!='QUANT' or transfer['to']!='CORE':
            raise ValueError('internal_transfer_scope')
        moved = cents(transfer['amount_cents'])
        if not moved or moved > round(100*sweep_cap(name,snapshot['monthly_state'],books['QUANT'].available/100,0)):
            raise ValueError('internal_transfer_exceeds_frozen_rule')
        books['QUANT'].available -= moved
        # The frozen strategy makes the other sleeve eligible next session.
    return dict(orders=len(orders), unique_paper_fills=len(ids),internal_transfer_in_transit_cents=moved,
                books={label:book.result() for label,book in books.items()})


def validate_packet(packet, now):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now=now.astimezone(ET)
    cal=exchange_calendars.get_calendar('XNYS')
    day=now.date().isoformat()
    if not cal.is_session(day) or not cal.session_open(day)<=now<cal.session_close(day):
        raise ValueError('outside_regular_session')
    if packet['frozen_strategy_sha256']!=FROZEN_SHA or set(packet['tracks'])!=set(TRACKS):
        raise ValueError('wrong_frozen_candidate')
    snapshot=packet['opening_snapshot']
    fresh(timestamp(snapshot['asof']),now)
    balances(snapshot)
    validate_deposit(packet['deposit'],snapshot,now)
    membership=packet['universe']
    if membership['asof_session']!=cal.previous_session(day).date().isoformat():
        raise ValueError('stock_universe_not_frozen_before_session')
    symbols=membership['symbols']
    if not symbols or len(symbols)!=len(set(symbols)):
        raise ValueError('invalid_universe')
    return now, snapshot, set(symbols)


def run(packet, now):
    now, snapshot, symbols = validate_packet(packet, now)
    sweep_cap=transfer_rule() if any(track.get('internal_transfer') for track in packet['tracks'].values()) else None
    results={name:paper_track(name,packet['tracks'][name],snapshot,symbols,packet['quotes'],now,sweep_cap)
             for name in TRACKS}
    # Fixture runs and validated data packets cannot create real deployment acceptance.
    return dict(status='PAPER_CHECK_COMPLETED',
                eligible_for_live_activation=False, input_sha256=canonical(packet),
                opening_snapshot_sha256=canonical(snapshot), tracks=results,
                broker_writes=0,telegram_sent=0)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('packet',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    result=run(json.loads(args.packet.read_text()),datetime.now(ET))
    with args.output.open('x') as output:
        json.dump(result,output,indent=2)
        output.write('\n')
