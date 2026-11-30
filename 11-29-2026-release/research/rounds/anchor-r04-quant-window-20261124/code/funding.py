"""Deposit $100 on the first exchange session of each of the first four weeks."""
from datetime import date

def schedule(days):
    seen={}
    result={}
    for day in days:
        month=day[:7]
        week=date.fromisoformat(day).isocalendar()[:2]
        weeks=seen.setdefault(month,[])
        if week not in weeks:
            weeks.append(week)
            if len(weeks)<=4:
                result[day]=len(weeks)
    return result


TIMINGS = ('standard','late_one','irregular','uneven')


def funding_schedule(days, timing):
    base = schedule(days)
    if timing == 'standard':
        return base
    by_month = {}
    for day in days:
        by_month.setdefault(day[:7], []).append(day)
    actual = {}
    for month, sessions in by_month.items():
        intended = [(i,base[d]) for i,d in enumerate(sessions) if d in base]
        assert len(intended)==4, month
        previous = -1
        month_index = int(month[:4])*12+int(month[5:])
        for i, slot in intended:
            delay = 1 if timing=='late_one' else (month_index+slot*3)%5
            j = min(max(i+delay,previous+1), len(sessions)-1-(4-slot))
            assert previous<j and i<=j
            actual[sessions[j]] = slot
            previous = j
    return actual

def funded_amount(day, slot, timing):
    if slot is None:
        return 0.
    if timing != 'uneven':
        return 100.
    rotation=(int(day[:4])*12+int(day[5:7]))%4
    return (60.,130.,80.,130.)[(slot-1+rotation)%4]
