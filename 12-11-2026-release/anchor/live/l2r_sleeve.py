"""L2R：核心的杠杆附加仓位（研究 R82/R110/R115/R117/R119；用户 2026-12-09："可以这个实盘上线吧，但目前不要开启"）。

规则（与 R110 相同，只按实盘时序落地）：
* 每笔核心定投 / 分红再投的 20%（向下取整到分）买仓位：QQQ 前一交易日收盘高于 200 日均线（含该日）持有 TQQQ，否则持有 SGOV。
* 信号变了：10:00–15:50 ET 卖掉不该持有的那只，卖出所得记入 L2R 资金池，再用资金池买该持有的那只。
* 每年第一个交易日（开启那年是开启后第一个交易日）把仓位调回"核心三只 ETF + 仓位"的 20%：
  - 仓位不足：按比例卖核心三只 ETF，所得进 L2R 资金池，再买仓位；
  - 仓位超出：卖仓位 (超出额 / 0.8)，所得留在核心现金，由下一笔定投按 80/20 再投，投完正好回到 20%。
* 仓位的分红并入核心分红池（与其他核心分红一样再投，其中 20% 回到仓位）。

开关：同目录 l2r-policy.json 的 enabled。为 false 时本模块不产生任何订单、不加任何行情字段，
其他模块只在遇到带 l2r 标记的历史成交时才走新分支（关着时不存在这种成交），行为与未装时相同。
"""
from datetime import time
from decimal import Decimal, ROUND_DOWN
import json
from pathlib import Path

import exchange_calendars

from paper_forward import CORE, ET, L2R_SYMBOLS, cents, shares
from sale_credit import booked_order_cap

POLICY = json.loads(Path(__file__).with_name('l2r-policy.json').read_text())
ENABLED = POLICY['enabled'] is True
SHARE = Decimal(POLICY['share'])
ON, OFF = POLICY['on_symbol'], POLICY['off_symbol']
SMA_DAYS = int(POLICY['sma_days'])
WINDOW = tuple(time(*map(int, x.split(':'))) for x in POLICY['window_et'])
if {ON, OFF} != L2R_SYMBOLS or not Decimal(0) < SHARE < 1 or SMA_DAYS != 200 or WINDOW != (time(10), time(15, 50)):
    raise ValueError('l2r_policy_invalid')
MIN_CENTS = 100
SELF_VERIFIED = ('buy', 'switch', 'up', 'down')   # 'batch' 随定投批次，由 core_schedule.verify_core_order 核对
MICRO = Decimal('0.000001')
REBALANCE_SQL = '''CREATE TABLE IF NOT EXISTS anchor_l2r_rebalances (
    year TEXT PRIMARY KEY, session TEXT NOT NULL, computed_at TEXT NOT NULL, facts TEXT NOT NULL, legs TEXT NOT NULL)'''


def in_window(now):
    local = now.astimezone(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    day = local.date().isoformat()
    return (cal.is_session(day) and WINDOW[0] <= local.time() < WINDOW[1]
            and cal.session_open(day) <= local < cal.session_close(day))


def signal(sessions, closes):
    """QQQ 前一交易日收盘 vs 200 日均线（含该日）。closes 与 sessions 一一对应、按时间升序，最后一天 = 信号日。"""
    if len(sessions) != len(closes) or len(closes) < SMA_DAYS + 1:
        raise ValueError('l2r_signal_history_short')
    values = [shares(c) for c in closes[-(SMA_DAYS + 1):]]
    if not all(values):
        raise ValueError('l2r_signal_close_invalid')
    # 未复权价：遇到疑似拆股（单日 −30% 以下或 +43% 以上）就不给信号，宁可等。
    if any(not Decimal('0.7') <= b / a <= Decimal('1.43') for a, b in zip(values, values[1:])):
        raise ValueError('l2r_signal_split_suspect')
    window = values[1:]
    sma = sum(window) / SMA_DAYS
    close = window[-1]
    return dict(known_through=sessions[-1], close=str(close), sma200=str(sma), hold=ON if close > sma else OFF)


def current_hold(frame, prior):
    row = frame.get('l2r')
    if not row or row.get('known_through') != prior or row.get('hold') not in L2R_SYMBOLS:
        return None
    return row['hold']


def pool_capacity(books, broker):
    """L2R 资金池能花的钱：不超过资金池、核心可用现金（扣分红池）和券商无杠杆购买力。"""
    total = max(0, cents(books['cash_cents']['CORE']) - 25)
    dividend = cents(books.get('core_dividend_cents', 0))
    return max(0, min(cents(books.get('l2r_pool_cents', 0)), total - dividend, booked_order_cap(books, broker)))


def attempted(db, order_id):
    """这个订单号已经做完了：券商那边已有结果（成交、撤销、拒绝），或提交前失败满 3 次。

    正在执行中的（预留、提交中、已提交）不算：执行器提交前会重算一次计划，那时这笔单必须还在计划里。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_intents' AND type='table'").fetchone():
        return False
    rows = db.execute("SELECT state, broker_id FROM native_intents WHERE json_extract(order_json,'$.id')=?",
                      (order_id,)).fetchall()
    clean = sum(1 for state, broker_id in rows if state == 'REJECTED_BEFORE_SUBMIT' and broker_id is None)
    return clean >= 3 or any(state in ('FILLED', 'CANCELED', 'REJECTED') or state == 'REJECTED_BEFORE_SUBMIT' and broker_id
                             for state, broker_id in rows)


def _floor(value):
    return value.quantize(MICRO, rounding=ROUND_DOWN)


def _held(books):
    return {s: shares(q) for s, q in books['positions']['CORE'].items() if shares(q)}


def _priced(broker, symbols, now):
    from anchor_broker import verify_quote
    prices = {}
    for symbol in symbols:
        quote = broker['quotes'][symbol]
        verify_quote(quote, now)
        prices[symbol] = (shares(quote['last']), shares(quote['bid']))
    return prices


def rebalance_legs(db, books, broker, now):
    """当天要执行的调仓卖单（算一次就存下，重启或重算都不变）。

    每个自然年只算一次：当年第一次进入 L2R 窗口时（正常就是当年第一个交易日 10:00；开启那年就是开启后第一次进窗口；
    服务若整天停着，就顺延到恢复后的第一个窗口）。卖单只在算出的那一天有效。"""
    day = now.astimezone(ET).date().isoformat()
    year = day[:4]
    db.execute(REBALANCE_SQL)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT session, legs FROM anchor_l2r_rebalances WHERE year=?', (year,)).fetchone()
        if row:
            return json.loads(row[1]) if row[0] == day else []
        held = _held(books)
        prices = _priced(broker, sorted(held), now)
        pool = Decimal(cents(books.get('l2r_pool_cents', 0))) / 100
        core = {s: q for s, q in held.items() if s in CORE}
        sleeve = {s: q for s, q in held.items() if s in L2R_SYMBOLS}
        core_value = sum((q * prices[s][0] for s, q in core.items()), Decimal(0))
        sleeve_value = sum((q * prices[s][0] for s, q in sleeve.items()), Decimal(0))
        gap = SHARE * (core_value + sleeve_value + pool) - (sleeve_value + pool)
        legs = []
        if gap >= 1 and core_value > 0:
            for symbol, quantity in sorted(core.items()):
                q = _floor(quantity * gap / core_value)
                if q * prices[symbol][1] >= 1:
                    legs.append(dict(id=f'{day}:{symbol}:l2r-rebal', symbol=symbol, side='SELL', book='CORE',
                                     quantity=str(q), l2r='up'))
        elif gap <= -1 and sleeve_value > 0:
            sell = min(-gap / (1 - SHARE), sleeve_value)
            for symbol, quantity in sorted(sleeve.items()):
                q = min(quantity, _floor(quantity * sell / sleeve_value))
                if q * prices[symbol][1] >= 1:
                    legs.append(dict(id=f'{day}:{symbol}:l2r-rebal', symbol=symbol, side='SELL', book='CORE',
                                     quantity=str(q), l2r='down'))
        facts = dict(core_value=str(core_value), sleeve_value=str(sleeve_value), pool=str(pool), gap=str(gap))
        db.execute('INSERT INTO anchor_l2r_rebalances VALUES (?,?,?,?,?)',
                   (year, day, now.isoformat(), json.dumps(facts, sort_keys=True), json.dumps(legs, sort_keys=True)))
        return legs


def actions(books, broker, now, db, hold):
    """窗口内的 L2R 订单，按顺序：调仓卖单、换仓卖单、资金池买单。已经用过的订单号不再给出。"""
    day = now.astimezone(ET).date().isoformat()
    held = _held(books)
    orders = list(rebalance_legs(db, books, broker, now))
    for symbol in sorted(L2R_SYMBOLS - {hold}):
        if held.get(symbol):
            orders.append(dict(id=f'{day}:{symbol}:l2r-switch', symbol=symbol, side='SELL', book='CORE',
                               quantity=str(held[symbol]), l2r='switch'))
    amount = pool_capacity(books, broker)
    if amount >= MIN_CENTS:
        orders.append(dict(id=f'{day}:{hold}:l2r-buy:{cents(books["l2r_pool_cents"])}', symbol=hold, side='BUY',
                           book='CORE', budget_cents=amount, core_source='L2R', l2r='buy'))
    from anchor_broker import verify_quote
    out = []
    for order in orders:
        if attempted(db, order['id']):
            continue
        verify_quote(broker['quotes'][order['symbol']], now)
        out.append(order)
    return out


def verify_l2r_order(db, order, books, broker, now):
    """最后一道核对：只在开关开着、窗口内，订单必须与账本 / 已存的调仓单完全一致。"""
    tag, symbol, side = order.get('l2r'), order['symbol'], order['side']
    if not ENABLED or not in_window(now) or order.get('book') != 'CORE' or tag not in SELF_VERIFIED:
        raise ValueError('l2r_order_not_allowed')
    day = now.astimezone(ET).date().isoformat()
    held = _held(books)
    if tag == 'buy':
        if (side, order.get('core_source')) != ('BUY', 'L2R') or symbol not in L2R_SYMBOLS:
            raise ValueError('l2r_order_not_allowed')
        if not order['id'].startswith(f'{day}:{symbol}:l2r-buy:') or cents(order['budget_cents']) > pool_capacity(books, broker):
            raise ValueError('l2r_buy_exceeds_pool')
    elif tag == 'switch':
        if side != 'SELL' or symbol not in L2R_SYMBOLS or order['id'] != f'{day}:{symbol}:l2r-switch' \
                or shares(order['quantity']) != held.get(symbol):
            raise ValueError('l2r_switch_mismatch')
    else:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='anchor_l2r_rebalances'").fetchone():
            raise ValueError('l2r_rebalance_unrecorded')
        row = db.execute('SELECT session, legs FROM anchor_l2r_rebalances WHERE year=?', (day[:4],)).fetchone()
        if not row or row[0] != day or order not in json.loads(row[1]):
            raise ValueError('l2r_rebalance_unrecorded')
        if (tag == 'up') != (symbol in CORE) or side != 'SELL':
            raise ValueError('l2r_order_not_allowed')
