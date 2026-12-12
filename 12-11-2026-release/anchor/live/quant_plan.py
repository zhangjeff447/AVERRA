"""Translate the frozen quant targets and risk state into native order decisions."""
from decimal import Decimal
import math

import exchange_calendars
import numpy as np
import pandas as pd

from anchor_broker import verify_quote
from core_schedule import ANCHOR_POLICY, batch_id, core_batches, core_window_open, source_capacity
from paper_forward import CORE, ET, FROZEN_SHA, L2R_SYMBOLS, TRACKS, cents, fresh, identity, shares, timestamp
import l2r_sleeve as L2R
from sale_credit import booked_order_cap, sale_credit_proof
from trade_window import quant_window_open

def target_shares(basket, daily_close, official_open, *, calendar, prior, nav_cents, stage, cost_bps):
    """Use the frozen 64-session covariance and 25% annual volatility budget."""
    if not basket:
        return {}
    sessions = list(calendar.sessions_window(prior, -64).strftime('%Y-%m-%d'))
    weights = np.asarray([float(shares(row['weight'])) for row in basket])
    symbols = [row['symbol'] for row in basket]
    if len(symbols) != len(set(symbols)) or set(symbols) & CORE or len(symbols) > 5:
        raise ValueError('invalid_monthly_basket')
    if any(w <= 0 or w > .2 for w in weights) or weights.sum() > 1.000000001:
        raise ValueError('invalid_monthly_weights')
    normalized = {}
    for symbol in symbols:
        normalized[symbol] = [float(shares(daily_close[symbol][day])) for day in sessions]
        if not all(value > 0 for value in normalized[symbol]):
            raise ValueError('invalid_prior_close')
    returns = pd.DataFrame(normalized).pct_change().dropna()
    vol = math.sqrt(max(0., float(weights @ ((returns.cov() * 252).to_numpy()) @ weights)))
    scale = min(1., .25 / vol) if vol else 1.
    stage = shares(stage)
    if stage not in (Decimal('.5'), Decimal('.75'), Decimal(1)) or cost_bps not in (10, 50):
        raise ValueError('frozen_risk_stage_or_cost_unverified')
    equity = cents(nav_cents) / 100
    return {symbol: str(Decimal(math.floor(equity * weight * scale * float(stage) /
                         (float(shares(official_open[symbol])) * (1 + cost_bps / 10000)) * 1e6)) / 1_000_000)
            for symbol, weight in zip(symbols, weights, strict=True)}


def advance_risk(risk, day, prior_streak, *, flat, proceeds_clear, cal):
    """Use exchange sessions for the frozen 30-day pause and 50/75/100% recovery."""
    state = dict(risk)
    stage = shares(state['stage'])
    if stage not in (Decimal('.5'), Decimal('.75'), Decimal(1)):
        raise ValueError('unknown_risk_stage')
    if state['paused']:
        elapsed = len(cal.sessions_in_range(state['pause_day'], day)) - 1
        if elapsed >= ANCHOR_POLICY['quant_cooldown_sessions'] and flat and proceeds_clear and prior_streak >= 5:
            state.update(paused=False, stage='0.5', resume_day=day, cycle_peak=state['unit'])
    elif stage < 1 and prior_streak >= 5:
        elapsed = len(cal.sessions_in_range(state['resume_day'], day)) - 1
        if stage == Decimal('.5') and elapsed >= 5:
            state['stage'] = '0.75'
        elif stage == Decimal('.75') and elapsed >= 10:
            state['stage'] = '1'
    return state


def close_risk(risk, day, *, nav_cents, deposit_cents, transfer_out_cents, cal):
    """Advance drawdown once per completed session, excluding actual cash flows."""
    previous_day = risk.get('valued_through')
    if previous_day == day:
        raise ValueError('duplicate_daily_quant_valuation')
    if previous_day and cal.previous_session(day).date().isoformat() != previous_day:
        raise ValueError('missing_quant_valuation_session')
    prior_basis = cents(risk['prior_nav_cents']) + cents(deposit_cents)
    current = cents(nav_cents)
    unit = shares(risk['unit'])
    if prior_basis:
        unit *= Decimal(current + cents(transfer_out_cents)) / prior_basis
    peak = max(shares(risk['cycle_peak']), unit)
    state = dict(risk, prior_nav_cents=current, valued_through=day, unit=str(unit), cycle_peak=str(peak))
    if not state['paused'] and unit <= Decimal('.9') * peak:
        state.update(paused=True, pause_day=day)
    return state


def selective_t0_limit(sales, *, day, state, needed_cents, settled_cents, spent_cents, broker_extra_cents):
    """Only credit proven Quant sale proceeds that are still unsettled."""
    if state != 'STRONG_BULL' or cents(needed_cents) <= cents(settled_cents):
        return 0
    seen = set()
    total = 0
    for sale in sales:
        fill_id = identity(sale['fill_id'])
        if fill_id in seen:
            raise ValueError('duplicate_sale_credit')
        seen.add(fill_id)
        if (sale['book'], sale['session'], sale['status']) == ('QUANT', day, 'FILLED_UNSETTLED'):
            total += cents(sale['net_cents'])
    remaining = max(0, total // 4 - cents(spent_cents))
    return min(needed_cents - settled_cents, remaining, cents(broker_extra_cents))


def quant_plan(frame, books, broker, now, banned=frozenset()):
    """Return only orders justified by the passed-in frozen target and verified quote."""
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now = now.astimezone(ET)
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.date().isoformat()
    if not cal.is_session(day) or not cal.session_open(day) <= now < cal.session_close(day):
        return {'reason': 'OUTSIDE_REGULAR_SESSION', 'decisions': []}
    if quant_window_open(now, cal):
        return _quant_signals(frame, books, broker, now, cal, day, banned)
    try:
        plan = _quant_signals(frame, books, broker, now, cal, day, banned)
        observation = {'signal': plan['reason'], 'candidates': [
            {key: decision['order'][key] for key in ('symbol','side')}
            for decision in plan['decisions']]}
    except (KeyError, ValueError) as exc:
        observation = {'signal': 'WAIT_QUANT_SIGNAL_DATA', 'candidates': [], 'error_type': type(exc).__name__}
    return {'reason': 'OUTSIDE_QUANT_WINDOW', 'decisions': [], 'quant_observation': observation}


def _quant_signals(frame, books, broker, now, cal, day, banned=frozenset()):
    prior = cal.previous_session(day).date().isoformat()
    if frame['known_through'] != prior or frame['strategy_sha256'] != FROZEN_SHA:
        raise ValueError('unverified_prior_session_signals')
    fresh(timestamp(books['as_of']), now)
    fresh(timestamp(broker['as_of']), now)
    if books['account_hash'] != broker['account_hash']:
        raise ValueError('book_account_mismatch')
    held = {s: shares(q) for s, q in books['positions']['QUANT'].items() if shares(q)}
    if set(held) & CORE:
        raise ValueError('core_lot_in_quant_book')
    if L2R.ENABLED and (set(held) | set(frame['targets'])) & L2R_SYMBOLS:
        raise ValueError('l2r_symbol_in_quant_book')
    if not held and (frame['paused'] or frame['stress'] is True):
        return {'reason': 'VOLATILITY_OR_DRAWDOWN_WAIT', 'decisions': []}
    targets = {} if frame['paused'] else {s: shares(q) for s, q in frame['targets'].items()}
    if set(targets) & CORE:
        raise ValueError('core_signal_in_quant_plan')
    ma200_exits = set()
    for symbol in held:
        if symbol not in targets:
            continue
        trade_context = frame['market'][symbol]
        if shares(trade_context['previous_close']) < shares(trade_context['ma200']):
            targets.pop(symbol)
            ma200_exits.add(symbol)
    # 用户 2026-11-28 确认：与回测一致，本月已因跌破 200 日线卖出的股票，当月不再买回。
    for symbol in banned:
        if symbol in targets:
            targets.pop(symbol)
            if symbol in held:
                ma200_exits.add(symbol)

    metadata = dict(strategy_sha256=FROZEN_SHA, funding_mode=TRACKS[0], signal_through=prior,
                    volatility_allows_quant_buy=not frame['paused'] and frame['stress'] is False,
                    eligible_buys=sorted(targets), books=books)
    exits = []
    for symbol, qty in sorted(held.items()):
        excess = qty - targets.get(symbol, Decimal(0))
        if excess <= 0:
            continue
        verify_quote(broker['quotes'][symbol], now)
        sellable = shares(broker['positions'][symbol]['sellable'])
        if sellable < excess:
            raise ValueError('target_exit_sellable_shortfall')
        if excess < qty and excess * shares(broker['quotes'][symbol]['bid']) < 1:
            continue
        basis = shares(books['quant_basis'][symbol])
        if not basis:
            raise ValueError('basis_missing_for_exit')
        exits.append(dict(metadata, order=dict(id=f'{day}:{symbol}:' + ('ma200-exit' if symbol in ma200_exits else 'exit'), symbol=symbol, side='SELL',
                                               book='QUANT', quantity=str(excess), basis_per_share=str(basis))))
    if exits or not metadata['volatility_allows_quant_buy']:
        return {'reason': 'EXITS' if exits else 'VOLATILITY_OR_DRAWDOWN_WAIT', 'decisions': exits}

    demands = {}
    for symbol, target in sorted(targets.items()):
        missing = target - held.get(symbol, Decimal(0))
        if missing <= 0:
            continue
        market = frame['market'][symbol]
        if market['open_session'] != day:
            raise ValueError('opening_print_session_mismatch')
        previous, opened = map(shares, (market['previous_close'], market['official_open']))
        if not previous or not opened:
            raise ValueError('opening_gap_evidence_missing')
        gap = opened / previous - 1
        observations = market.get('opening_price_checks') or ([market['open_proxy']] if market.get('open_proxy') else [])
        if any((gap <= bound) != (shares(value)/previous-1 <= bound)
               for bound in (Decimal('-.07'), Decimal('-.03')) for value in observations):
            continue
        if gap <= Decimal('-.07') or (gap <= Decimal('-.03') and not market['delay_confirmed']):
            continue
        verify_quote(broker['quotes'][symbol], now)
        ask = shares(broker['quotes'][symbol]['ask'])
        demands[symbol] = missing * ask * 100
    request = sum(demands.values(), Decimal(0))
    safe = min(cents(books['cash_cents']['QUANT']), booked_order_cap(books, broker))
    regime = frame.get('regime')
    proof = sale_credit_proof(books, broker, regime, day) if request > safe else None
    extra = int(shares(proof['broker_credit'])*100) if proof else 0
    scale = min(Decimal(1), Decimal(safe + extra) / request) if request else Decimal(0)
    decisions = []
    for symbol, demand in demands.items():
        budget = int(demand * scale)
        if budget >= 100:
            order = dict(id=f'{day}:{symbol}:entry', symbol=symbol, side='BUY', book='QUANT', budget_cents=budget)
            if budget > safe:
                order['t0_authorization'] = proof
            decisions.append(dict(metadata, order=order, market_regime=regime))
    return {'reason': 'ENTRIES' if decisions else 'NO_ELIGIBLE_ORDERS', 'decisions': decisions}


def core_plan(frame, books, broker, now, policy, db):
    """Only the booked dividend pool can buy outside the two weekly slots."""
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    now = now.astimezone(ET)
    day = now.date().isoformat()
    cal = exchange_calendars.get_calendar('XNYS')
    if not cal.is_session(day) or not cal.session_open(day) <= now < cal.session_close(day):
        return {'reason': 'OUTSIDE_CORE_WINDOW', 'decisions': []}
    l2r_now = L2R.ENABLED and L2R.in_window(now)
    if not core_window_open(now) and cents(books.get('core_dividend_cents', 0)) < 100 and not l2r_now:
        return {'reason': 'OUTSIDE_CORE_WINDOW', 'decisions': []}
    prior = cal.previous_session(day).date().isoformat()
    if frame['known_through'] != prior or frame['strategy_sha256'] != FROZEN_SHA:
        raise ValueError('unverified_prior_session_signals')
    fresh(timestamp(books['as_of']), now)
    fresh(timestamp(broker['as_of']), now)
    if books['account_hash'] != broker['account_hash']:
        raise ValueError('book_account_mismatch')
    regime = frame['regime']
    allocation = frame.get('core_r41')
    if not allocation or allocation.get('known_through') != prior:
        return {'reason': 'WAIT_CORE_R41_INPUTS', 'decisions': []}
    qqq = shares(allocation['qqq_share'])
    smh = shares(allocation['smh_share'])
    if not Decimal('.05') <= qqq <= Decimal('.60') or not Decimal('.05') <= smh <= Decimal('.95'):
        raise ValueError('invalid_core_r41_weights')
    # 2026-12-09 L2R: without a verified signal, or while the user holds TQQQ/SGOV in their own (OUTSIDE) shares,
    # the sleeve pauses and the weekly batch buys the core ETFs only; the reason is recorded as core_status.
    hold, l2r_status = None, None
    if L2R.ENABLED:
        hold = L2R.current_hold(frame, prior)
        if hold is None:
            l2r_status = 'WAIT_L2R_SIGNAL'
        elif set(books.get('outside_positions') or ()) & L2R_SYMBOLS:
            hold, l2r_status = None, 'L2R_SYMBOL_HELD_OUTSIDE'
    weights = {'VOO': 1 - smh, 'SMH': smh}
    if regime == 'DEFENSIVE':
        policy = dict(policy, core_floor={'VOO': '0', 'SMH': '0'})
    budgets = core_batches(db, books, broker, now, weights, state=regime, policy=policy,
                           qqq_share=qqq, l2r_hold=hold)
    minimum = int(shares(policy['execution']['minimum_notional']) * 100)
    orders = []
    if l2r_now and hold:
        try:
            orders = [dict(order=order, books=books, strategy_sha256=FROZEN_SHA, funding_mode=TRACKS[0],
                           signal_through=prior) for order in L2R.actions(books, broker, now, db, hold)]
        except (KeyError, ValueError, ArithmeticError):
            l2r_status = 'WAIT_L2R_DATA'
    for source in ('DIVIDEND', 'WEEKLY'):
        capacity = source_capacity(books, broker, source)
        for symbol, budget in budgets.get(source, {}).items():
            if minimum <= budget <= capacity:
                verify_quote(broker['quotes'][symbol], now)
                order = dict(id=f'{batch_id(now, source)}:{symbol}', book='CORE', side='BUY', symbol=symbol,
                             budget_cents=budget, core_source=source, core_regime=regime)
                if symbol in L2R_SYMBOLS:
                    order['l2r'] = 'batch'
                orders.append(dict(order=order, books=books, strategy_sha256=FROZEN_SHA,
                                   funding_mode=TRACKS[0], signal_through=prior))
    result = {'reason': 'CORE_BUY' if orders else 'CORE_CASH_BELOW_MINIMUM', 'decisions': orders}
    if l2r_status:
        result['l2r_status'] = l2r_status
    return result
