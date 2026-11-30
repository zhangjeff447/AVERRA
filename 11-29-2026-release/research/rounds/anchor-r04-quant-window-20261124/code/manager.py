"""Research-only capital manager, operating on two independent sleeve journals."""
import math

# (monthly quant allocation in $100 units by state, eligible sweep states, sweep cap)
POLICIES = {
    'demand_defense': ((1,1,1,1), (), 0),
    'demand_defense_bull_transfer100': ((1,1,1,1), ('RISK_ON','STRONG_BULL'), 100),
    'demand_defense_recovery_bull_transfer100': ((1,1,1,1), ('RISK_ON','STRONG_BULL'), 100),
    'demand_defense_recovery_bull50_transfer100': ((1,1,.5,.5), ('RISK_ON','STRONG_BULL'), 100),
    'bull50_transfer100': ((1,1,.5,.5), ('RISK_ON','STRONG_BULL'), 100),
    'fixed25': ((1,1,1,1), (), 0),
    'def300': ((3,1,1,1), (), 0),
    'def300_bull0': ((3,1,0,0), (), 0),
    'bull_transfer100': ((1,1,1,1), ('RISK_ON','STRONG_BULL'), 100),
    'def300_bull0_transfer100': ((3,1,0,0), ('RISK_ON','STRONG_BULL'), 100),
    'def300_bull0_transfer200': ((3,1,0,0), ('RISK_ON','STRONG_BULL'), 200),
    'def300_strong0_transfer100': ((3,1,1,0), ('STRONG_BULL',), 100),
    'def200_bull0_transfer100': ((2,1,0,0), ('RISK_ON','STRONG_BULL'), 100),
    'def150_bull50_transfer100': ((1.5,1,.5,.5), ('RISK_ON','STRONG_BULL'), 100),
    'def100_bull0_transfer100': ((1,1,0,0), ('RISK_ON','STRONG_BULL'), 100),
}
MODES = {name:spec[0] for name,spec in POLICIES.items()}


def transfer_amount(mode, state, cash, t0_used):
    _, states, cap = POLICIES[mode]
    if state not in states:
        return 0.
    # Only spare settled cash, after normal quant orders and a $300 reserve.
    spare = max(0., cash - max(0., t0_used) - 300.)
    return math.floor(min(cap, spare*.25)*100)/100

DEMAND_STATES = {
    'demand_defense': ('DEFENSIVE',),
    'demand_defense_bull_transfer100': ('DEFENSIVE',),
    'demand_defense_recovery_bull_transfer100': ('DEFENSIVE','RECOVERY'),
    'demand_defense_recovery_bull50_transfer100': ('DEFENSIVE','RECOVERY'),
}


def demand_allowance(mode, state, slot, already_added):
    if state not in DEMAND_STATES.get(mode, ()) or slot not in (2,3):
        return 0.
    return min(100., max(0., 200. - already_added))
