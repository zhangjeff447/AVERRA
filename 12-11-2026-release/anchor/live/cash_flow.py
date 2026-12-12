"""Classify completed account cash events without guessing from balance changes."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os

import exchange_calendars

from paper_forward import CORE, ET, identity, shares, timestamp

CORE_REGIMES = ("DEFENSIVE", "RECOVERY", "RISK_ON", "STRONG_BULL")


def monthly_core_budget(regime):
    name = f"ANCHOR_CORE_MONTHLY_{regime}"
    try:
        value = Decimal(os.environ.get(name, "NaN"))
        if value.is_finite() and value >= 0 and value == value.quantize(Decimal("0.01")):
            return value
    except InvalidOperation:
        pass
    raise ValueError(f"Set {name} to a nonnegative dollar amount with up to two decimal places")


DEPOSIT_SPLIT_EFFECTIVE = datetime.fromisoformat('2026-12-11T18:58:47.458445-05:00')

def allocate_cash_events(events, *, since, now, regimes, quant_symbols, tagged=False, opening_month=None, core_symbols=CORE):
    """core_symbols: dividends of these go to CORE (2026-12-09: CORE plus any L2R symbol the agent bought for CORE)."""
    if events is None:
        return []
    if not isinstance(events, list):
        raise ValueError('cash_event_history_invalid')
    cal = exchange_calendars.get_calendar('XNYS')
    seen = {}
    for event in events:
        at = timestamp(event['received_at'])
        if at <= since:
            continue
        event_id = identity(event.get('id'))
        previous = seen.setdefault(event_id, event)
        if previous != event:
            raise ValueError('conflicting_cash_event')
    states = {}
    paid = defaultdict(Decimal)
    if opening_month and opening_month[0]:
        month = since.astimezone(ET).strftime('%Y-%m')
        paid[month] = Decimal(opening_month[0]) / 100
        states[month] = opening_month[1]
    credits = []
    for event in sorted(seen.values(), key=lambda e: (timestamp(e['received_at']), e['id'])):
        at = timestamp(event['received_at'])
        if at > now or event.get('source') != 'broker' or event.get('status') != 'completed':
            raise ValueError('cash_event_not_completed')
        if event.get('currency', 'USD') != 'USD':
            raise ValueError('cash_event_currency')
        amount = shares(event['net_amount'])
        if not amount:
            raise ValueError('zero_cash_event')
        if event['kind'] == 'DEPOSIT':
            day = at.astimezone(ET).date().isoformat()
            month = day[:7]
            if month not in states:
                session = cal.date_to_session(day, direction='next')
                prior = cal.previous_session(session).date().isoformat()
                state = regimes.get(prior)
                if state not in CORE_REGIMES:
                    raise ValueError('missing_regime_at_first_monthly_deposit')
                states[month] = state
            threshold = monthly_core_budget(states[month])
            before = paid[month]
            paid[month] += amount
            quant = max(Decimal(0), paid[month]-threshold) - max(Decimal(0), before-threshold)
            if at >= DEPOSIT_SPLIT_EFFECTIVE:
                quant = (quant * Decimal("0.70")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif event['kind'] == 'DIVIDEND':
            symbol = event.get('symbol')
            if symbol in core_symbols:
                quant = Decimal(0)
            elif symbol in quant_symbols:
                quant = amount
            else:
                raise ValueError('dividend_sleeve_unknown')
        else:
            raise ValueError('unsupported_cash_event')
        credit = (at, amount - quant, quant)
        credits.append((*credit, event['kind']) if tagged else credit)
    return credits
