"""Monthly funding allocation. Freeze the state before the first installment."""
STATES = ('DEFENSIVE', 'RECOVERY', 'RISK_ON', 'STRONG_BULL')
from manager import MODES
from funding import funded_amount

def allocation(days, installments, calendar, signals, mode, timing="standard"):
    by_state = dict(zip(STATES, MODES[mode], strict=True))
    monthly = {}
    quant = {}
    month_paid = {}
    for day in days:
        slot = installments.get(day)
        if slot is None:
            continue
        month = day[:7]
        previous = calendar.previous_session(day).date().isoformat()
        state = monthly.setdefault(month, signals[previous].state)
        amount=funded_amount(day,slot,timing)
        core_threshold=400.-100.*by_state[state]
        before=month_paid.get(month,0.)
        after=before+amount
        quant[day]=max(0.,after-core_threshold)-max(0.,before-core_threshold)
        month_paid[month]=after
    return quant, monthly
