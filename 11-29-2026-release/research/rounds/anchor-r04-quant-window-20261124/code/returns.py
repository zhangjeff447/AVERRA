"""Cash-flow-adjusted performance for a portfolio funded at the session open."""
from datetime import date, timedelta
from math import isfinite


def performance(curve):
    deposit_rows = [(date.fromisoformat(row['day']), row['deposit']) for row in curve if row['deposit']]
    start = deposit_rows[0][0]
    end = date.fromisoformat(curve[-1]['day'])
    final = curve[-1]['nav']
    invested = sum(amount for _, amount in deposit_rows)
    def npv(rate):
        return final/(1+rate)**((end-start).days/365.25) - sum(
            amount/(1+rate)**((day-start).days/365.25) for day, amount in deposit_rows)
    lo, hi = -.99, 10.
    assert npv(lo)>0>npv(hi)
    for _ in range(100):
        mid = (hi+lo)/2
        if npv(mid)>0:
            lo = mid
        else:
            hi = mid
    peak, dd, unit, previous = 1., 0., 1., 0.
    for row in curve:
        opening_capital = previous+row['deposit']
        if opening_capital==0 and row['nav']==0:
            continue
        assert opening_capital>0 and isfinite(row['nav'])
        unit *= row['nav']/opening_capital
        peak = max(peak, unit)
        dd = max(dd, 1-unit/peak)
        previous = row['nav']
    return dict(final=final,invested=invested,net_profit=final-invested,irr=(lo+hi)/2,
                max_drawdown=dd,time_weighted_return=unit-1,cash=curve[-1]['cash'])
