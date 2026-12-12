"""Pre-open quotes for the morning debate (added 2026-12-09).

ETF pre-market last trade and Nasdaq-100 / S&P 500 futures, each compared with the prior
regular-session close. Read from Yahoo's public chart route, sealed once per day, and handed to
Agent B as dated context. Pre-market liquidity is thin; these rows are context for the debate and
the morning message, never a trading signal or a closing-price check.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from etf.calendar import ET, exchange, previous_session
from research.holdings_technicals import fetch
from research.ledger import read_seal, seal


INSTRUMENTS = {'QQQ': ('QQQ', 'ETF', ['QQQ']), 'SMH': ('SMH', 'ETF', ['SMH']), 'VOO': ('VOO', 'ETF', ['VOO']),
               'NQ': ('NQ=F', 'FUTURE', ['QQQ', 'SMH']), 'ES': ('ES=F', 'FUTURE', ['VOO'])}
LABELS = {'QQQ': 'QQQ', 'SMH': 'SMH', 'VOO': 'VOO', 'NQ': '纳指期货', 'ES': '标普期货'}
KIND = 'premarket_quote'
URL = 'https://query1.finance.yahoo.com/v8/finance/chart/{}?range=2d&interval=5m&includePrePost=true'
STALE = timedelta(minutes=30)
METHOD = ('Yahoo 5-minute extended-hours last trade compared with the prior regular close (ETF: official close; '
          'futures: the last 5-minute bar before that close). Thin pre-market liquidity; dated context only, '
          'no closing-price verification and no trading authority.')


def quote(body, symbol, instrument_type, day, now):
    """-> facts for one instrument, or ValueError. `now` is aware; `day` is the ET report day."""
    chart = body['chart']['result'][0]
    meta = chart['meta']
    if (meta['symbol'], meta['instrumentType'], meta['currency'], meta['exchangeTimezoneName']) != (
            symbol, instrument_type, 'USD', 'America/New_York'):
        raise ValueError('premarket_identity_mismatch')
    reference = previous_session(day)
    closed = exchange().session_close(reference).to_pydatetime().astimezone(ET)
    bars = []
    for stamp, close in zip(chart['timestamp'], chart['indicators']['quote'][0]['close'], strict=True):
        if type(close) in (int, float) and isfinite(close) and close > 0:
            bars.append((datetime.fromtimestamp(stamp, ET), float(close)))
    if instrument_type == 'ETF':
        at = datetime.fromtimestamp(meta['regularMarketTime'], ET)
        if abs((at - closed).total_seconds()) > 120:
            raise ValueError('premarket_reference_not_prior_close')
        base = float(meta['regularMarketPrice'])
        # Only today's pre-market trades; yesterday's after-hours is not a pre-open quote.
        after = [(t, c) for t, c in bars if t.date().isoformat() == day and t <= now]
    else:
        before = [c for t, c in bars if closed - timedelta(minutes=5) <= t < closed]
        if not before:
            raise ValueError('futures_reference_missing')
        base = before[-1]
        after = [(t, c) for t, c in bars if closed <= t <= now]
    if not after or not isfinite(base) or base <= 0:
        raise ValueError('premarket_no_trade')
    stamp, price = after[-1]
    if now - stamp > STALE:
        raise ValueError('premarket_stale')
    change = 100 * (price / base - 1)
    if abs(change) > 20:
        raise ValueError('premarket_change_out_of_range')
    return dict(reference_session=reference, reference_close=round(base, 4), price=round(price, 4),
                observed_at=stamp.isoformat(), change_pct=round(change, 4))


def records(root, day, now, *, getter=fetch, clock=lambda: datetime.now(timezone.utc)):
    """Fetch (once per day) and return the sealed pre-open rows that are available at `now`."""
    if now.tzinfo is None or now.astimezone(ET).date().isoformat() != day:
        return []
    folder = Path(root) / 'state/premarket' / day

    def one(item):
        key, (symbol, instrument_type, scope) = item
        path = folder / (key + '.json')
        try:
            if path.exists():
                record = read_seal(path)['payload']
            else:
                url = URL.format(symbol)
                raw = getter(url)
                facts = quote(json.loads(raw), symbol, instrument_type, day, now.astimezone(ET))
                record = dict(id='premarket:B:' + key, role='B', kind=KIND, scope=scope,
                              origin_id='market-price:yahoo:premarket:' + symbol, source_url=url,
                              raw_sha256=sha256(raw).hexdigest(), as_of=day, available_at=clock().isoformat(),
                              facts=dict(facts, instrument=key), methodology=METHOD)
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                seal(path, record)
            if record['id'] == 'premarket:B:' + key and record['as_of'] == day:
                return record
        except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError):
            return None

    with ThreadPoolExecutor(max_workers=len(INSTRUMENTS)) as pool:
        rows = list(pool.map(one, INSTRUMENTS.items()))
    return [row for row in rows if row is not None]


def line(rows):
    """One summary line for the morning message, or None."""
    shown = {r['facts']['instrument']: r for r in rows if r.get('kind') == KIND}
    if not shown:
        return None
    parts = []
    for key in INSTRUMENTS:
        if key in shown:
            parts.append(f"{LABELS[key]} {round(shown[key]['facts']['change_pct'], 2)+0.0:+.2f}%")
    latest = max(datetime.fromisoformat(r['facts']['observed_at']) for r in shown.values()).astimezone(ET)
    reference = next(iter(shown.values()))['facts']['reference_session']
    return f"盘前｜{' · '.join(parts)}（{latest:%H:%M} ET，较 {reference[5:]} 收盘）"
