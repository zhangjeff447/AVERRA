"""After close, compare the existing Quant entries against completed five-minute bars."""
from datetime import timedelta
import json
from math import isfinite

import exchange_calendars

from daily_inputs import alpaca_pages
from paper_forward import ET, timestamp

STEP = timedelta(minutes=5)
REFERENCES = ('SOXX','SMH')


def score(series, at, opened):
    observed = {}
    boundary = at.replace(minute=5*(at.minute//5),second=0,microsecond=0)
    for bar in series:
        start = timestamp(bar['t']).astimezone(ET)
        if start < opened or start+STEP > boundary:
            continue
        if (start in observed or start.second or start.microsecond or start.minute%5
                or not all(type(bar[k]) in (float,int) and isfinite(bar[k]) and bar[k]>0
                           for k in ('o','h','l','c','v'))
                or not bar['l']<=min(bar['o'],bar['c'])<=max(bar['o'],bar['c'])<=bar['h']):
            return {'status':'DATA_UNAVAILABLE'}
        observed[start] = bar
    range_end = opened+6*STEP
    needed = [opened+i*STEP for i in range((boundary-opened)//STEP)]
    if boundary < range_end+2*STEP or not all(t in observed for t in needed):
        return {'status':'DATA_UNAVAILABLE'}
    high = max(observed[opened+i*STEP]['h'] for i in range(6))
    closes = [observed[t]['c'] for t in needed if t >= range_end]
    if all(value > high for value in closes[-2:]):
        status='HELD_ABOVE'
    elif closes[-1] > high:
        status='ONE_CLOSE_ABOVE'
    elif any(value > high for value in closes[:-1]):
        status='FELL_BACK'
    else:
        status='NO_BREAKOUT'
    return dict(status=status,opening_range_high=high,last_close=closes[-1],
                as_of=boundary.isoformat())


def capture(state, now, write, *, fetch=alpaca_pages):
    """One after-close observation per session. Touches only a separate research file."""
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    day=now.astimezone(ET).date().isoformat()
    cal=exchange_calendars.get_calendar('XNYS')
    if not cal.is_session(day) or now < cal.session_close(day)+timedelta(minutes=20):
        return
    source=state/'cycles.jsonl'
    if not source.is_file():
        return
    dest=state/f'entry-observation-{day}.json'
    if dest.exists():
        return
    candidates={}
    instrumented=False
    with source.open() as stream:
        for line in stream:
            row=json.loads(line)
            if not timestamp(row['tick']).astimezone(ET).date().isoformat()==day or row.get('mode')!='LIVE' or row.get('entry_observation_schema')!=1:
                continue
            instrumented=True
            item=row['decision'].get('quant_entry_observation')
            if item:
                at=timestamp(item['at']).astimezone(ET)
                for symbol in item['symbols']:
                    if symbol not in candidates or at<candidates[symbol]:
                        candidates[symbol]=at
    if not instrumented:
        return
    if not candidates:
        write(dest,dict(day=day,status='NO_QUALIFIED_ENTRIES',entries=[]))
        return
    opened=cal.session_open(day).to_pydatetime().astimezone(ET)
    closed=cal.session_close(day).to_pydatetime().astimezone(ET)
    try:
        rows,hashes=fetch(set(candidates)|set(REFERENCES),opened,closed,adjustment='split',timeframe='5Min')
    except (OSError, ValueError) as exc:
        write(dest,dict(day=day,status='DATA_UNAVAILABLE',error=type(exc).__name__,
                        symbols=sorted(candidates)))
        return
    entries=[]
    for symbol, at in sorted(candidates.items()):
        if not opened<=at<closed:
            continue
        readings={s:score(rows.get(s,()),at,opened) for s in dict.fromkeys((symbol,*REFERENCES))}
        own=readings.pop(symbol)
        boundary=at.replace(minute=5*(at.minute//5),second=0,microsecond=0)+STEP
        prices={timestamp(b['t']):b['o'] for b in rows.get(symbol,())}
        start,end=prices.get(boundary),prices.get(boundary+6*STEP)
        result=round(10000*(end/start-1),2) if start and end and boundary+6*STEP<closed else None
        entries.append(dict(symbol=symbol,candidate_at=at.isoformat(),setup=own,
                            sector_reference=readings,next_30m_bp=result))
    write(dest,dict(day=day,status='OBSERVED',entries=entries,source_sha256=hashes))
