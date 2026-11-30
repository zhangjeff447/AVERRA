"""After close, record the R23 'EN1 wait for pullback' verdict for the current Quant targets.

Observation only: no order, no ledger, no risk state. Writes state/en1-shadow-<day>.json once per session.
EN1 (R23, exactly as backtested): a not-yet-held target may be bought next session if, at today's close,
    close <= center20                      (20-session least-squares line through closes, value at today)
 or close - support_zone <= ATR14          (support_zone = 10% quantile of the 20 lows before today)
otherwise it waits, and buys anyway once 10 sessions of the month have passed.
The daily OHLC is stored too, so the hypothetical EN1 fill can be compared with the real one each month.
"""
from datetime import timedelta
import json
from math import isfinite

import exchange_calendars

from daily_inputs import alpaca_pages
from paper_forward import ET, timestamp

SESSIONS = 40


def en1(bars):
    """bars: completed daily bars in session order, last one = today. Returns the EN1 reading or None."""
    if len(bars) < 22:
        return None
    o, h, l, c = ([float(b[k]) for b in bars] for k in 'ohlc')
    if not all(isfinite(x) and x > 0 for x in (*o, *h, *l, *c)):
        return None
    w = c[-20:]
    xs = range(20)
    mx, my = 9.5, sum(w) / 20
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, w)) / sum((x - mx) ** 2 for x in xs)
    center20 = my + slope * 9.5
    lows = sorted(l[-21:-1])
    pos = 0.1 * 19
    lo = int(pos)
    zone = lows[lo] + (lows[lo + 1] - lows[lo]) * (pos - lo)
    tr = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(len(c) - 14, len(c))]
    atr = sum(tr) / 14
    ok = c[-1] <= center20 or c[-1] - zone <= atr
    return dict(open=o[-1], high=h[-1], low=l[-1], close=c[-1], center20=round(center20, 4),
                support_zone=round(zone, 4), atr14=round(atr, 4), entry_ok_next_session=ok)


def capture(state, now, write, *, fetch=alpaca_pages):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    day = now.astimezone(ET).date().isoformat()
    cal = exchange_calendars.get_calendar('XNYS')
    if not cal.is_session(day) or now < cal.session_close(day) + timedelta(minutes=20):
        return
    dest = state / f'en1-shadow-{day}.json'
    if dest.exists():
        return
    source = state / 'session-frame.json'
    if not source.is_file():
        return
    cached = json.loads(source.read_text())
    if cached.get('day') != day:
        return
    targets = sorted((cached['frame'].get('targets') or {}).keys())
    if not targets:
        write(dest, dict(day=day, status='NO_TARGETS', targets={}))
        return
    sessions = [s.date().isoformat() for s in cal.sessions_window(day, -SESSIONS)]
    begin = cal.session_open(sessions[0]).to_pydatetime().astimezone(ET).replace(hour=0, minute=0)
    try:
        # A completed daily bar needs no recent SIP entitlement.
        end = cal.session_close(day).to_pydatetime() + timedelta(seconds=1)
        rows, hashes = fetch(set(targets), begin, end, adjustment='split')
    except (OSError, ValueError) as exc:
        write(dest, dict(day=day, status='DATA_UNAVAILABLE', error=type(exc).__name__, symbols=targets))
        return
    readings = {}
    for symbol in targets:
        by_day = {}
        for bar in rows.get(symbol, ()):
            by_day[timestamp(bar['t']).astimezone(ET).date().isoformat()] = bar
        bars = [by_day[s] for s in sessions if s in by_day]
        complete = len(bars) == len(sessions) and sessions[-1] in by_day
        readings[symbol] = en1(bars) if complete else None
    status = 'OBSERVED' if all(readings.values()) else 'PARTIAL'
    write(dest, dict(day=day, status=status, rule='R23_EN1', targets=readings, source_sha256=hashes))
