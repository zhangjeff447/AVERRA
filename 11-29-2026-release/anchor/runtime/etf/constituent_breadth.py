"""Admit a dated public-market signal and reduce only ordinary core buys."""
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from hashlib import sha256
import json

from .calendar import ET, exchange

RULE = 'SEC_TOP10_DAILY_WEEKLY_HALF_V1'
FUNDS = ('QQQ','SMH')


def load_day(folder, now, reference):
    local = now.astimezone(ET)
    day = local.date().isoformat()
    missing = dict(rule=RULE,status='UNAVAILABLE',funds={})
    path = folder/(day+'.json')
    try:
        if path.is_symlink() or path.stat().st_size>64_000:
            return missing
        envelope = json.loads(path.read_bytes())
        payload = envelope['payload']
        digest = sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        stamp = datetime.fromisoformat(payload['prepared_at'])
        before_open = local.replace(hour=9,minute=55,second=0,microsecond=0)
        if (digest!=envelope['sha256'] or payload['rule']!=RULE or payload['decision_day']!=day
                or payload['reference']!=reference or stamp.tzinfo is None or
                not exchange().session_close(reference).to_pydatetime()<=stamp<=min(now,before_open)):
            return missing
        funds = {}
        for fund in FUNDS:
            row = payload['funds'].get(fund)
            if not row or row['coverage']!=10:
                continue
            total, daily, weekly = (Decimal(str(row[key])) for key in ('weight','daily_down','weekly_down'))
            accepted = datetime.fromisoformat(row['accepted'])
            if (not all(n.is_finite() for n in (total,daily,weekly)) or not 0<total<=100
                    or not 0<=daily<=total or not 0<=weekly<=total or row['report']>reference
                    or accepted.tzinfo is None or accepted.astimezone(ET).date().isoformat()>=day):
                continue
            funds[fund] = dict(halve=daily>total/2 and weekly>total/2,holdings_as_of=row['report'],
                               daily_down_pct=row['daily_down'],weekly_down_pct=row['weekly_down'],
                               top10_weight_pct=row['weight'])
        return dict(rule=RULE,status='READY' if len(funds)==2 else 'PARTIAL' if funds else 'UNAVAILABLE',
                    reference=reference,evidence_sha256=digest,funds=funds)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return missing


def reduce_buys(orders, breadth):
    for order in orders:
        if order['side']!='BUY' or order['reason']!='ATTACK_CORE':
            continue
        # Preserve the original Nasdaq breadth filter for the replacement leg.
        fund = breadth['funds'].get('QQQ' if order['symbol']=='VOO' else order['symbol'])
        if fund and fund['halve']:
            before = Decimal(order['amount'])
            amount = (before/2).quantize(Decimal('.01'),rounding=ROUND_DOWN)
            order.update(amount=str(amount),quantity=str(amount/Decimal(order['price'])),
                         constituent_breadth_adjustment=dict(original_amount=str(before),
                            rule=RULE,evidence_sha256=breadth['evidence_sha256']))
