"""Capture scheduled, point-in-time prediction market evidence for Agent B."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from etf.calendar import ET
from report_calendar import scheduled
from ledger import digest, read_seal, seal
from research.polymarket_budget import reserve
from research.polymarket import event_markets, order_book


# Explicit contracts tied to official announcement times, not venue settlement dates.
WATCH = (
    dict(key='nvda-2026-11-17', slug='nvda-quarterly-earnings-nongaap-eps-11-17-2026-2pt53',
         condition='0x45ad2a74bf75ff0b855d89ca063f1971d8f2a75d2d024f948bafd2a5ecd4b684',
         release='2026-11-17T16:20:00-05:00', label='英伟达调整后 EPS 高于 $2.53',
         official='https://investor.nvidia.com/news/press-release-details/2026/NVIDIA-Sets-Conference-Call-for-Third-Quarter-Financial-Results/default.aspx'),
    dict(key='fomc-2026-12-09', slug='fed-decision-in-december-20260729232808632',
         condition='0x8a4196617dcb703e49d9bb36d3847bf6a75fd364dbd19f8d408ac944bf1a03d8',
         release='2026-12-09T14:00:00-05:00', label='美联储本次加息 25 基点',
         official='https://www.federalreserve.gov/newsevents/2026-december.htm'),
)
MIN_TILT = .85
MAX_SPREAD = .05
MIN_DEPTH = 100
MAX_QUOTE_AGE = timedelta(seconds=60)
MAX_CONFIRMATION_GAP = timedelta(hours=30)


def book_quality(book, now, release):
    if not book or book['spread'] is None:
        return 'MISSING_TWO_SIDED_QUOTE'
    observed = datetime.fromisoformat(book['observed_at'])
    fetched = datetime.fromisoformat(book['fetched_at'])
    if not observed <= fetched <= now < release or now-observed > MAX_QUOTE_AGE:
        return 'STALE_OR_INVALID_TIME'
    if not 0 <= book['spread'] <= MAX_SPREAD:
        return 'SPREAD_TOO_WIDE'
    if not all(book[key]>=MIN_DEPTH for key in ('bid_size_shares','ask_size_shares')):
        return 'INSUFFICIENT_DEPTH'
    return None


def fresh_book(book, now, release):
    return book_quality(book,now,release) is None


def observe(event, market, book, previous, now):
    """Update the prediction prospectively; earlier sealed records stay intact."""
    release = datetime.fromisoformat(event['release'])
    state = dict(status='WATCH', active_lock=previous.get('active_lock'), candidate=None, notice=None)
    if now >= release:
        outcome = market['settled_outcome']
        if outcome in ('Yes', 'No'):
            lock = state['active_lock']
            return dict(state, status='SETTLED', outcome=outcome, notice='SETTLED',
                        matches_lock=(outcome == lock['side']) if lock else None)
        return dict(state, status='AWAITING_SETTLEMENT')
    if market['closed'] or not fresh_book(book, now, release):
        return dict(state, status='QUALITY_UNVERIFIED')
    probability = book['midpoint']
    side = 'Yes' if probability >= MIN_TILT else 'No' if probability <= round(1-MIN_TILT, 2) else None
    last_candidate = previous.get('candidate')
    state.update(candidate=side, yes_price=probability, observed_at=book['observed_at'],
                 previous_yes_price=previous.get('yes_price'))
    lock = state['active_lock']
    if lock and ((lock['side'] == 'Yes' and probability < .5) or (lock['side'] == 'No' and probability > .5)):
        state.update(active_lock=None, notice='WITHDRAWN')
    elif lock:
        state['status'] = 'LOCKED'
    if not state['active_lock'] and side and last_candidate == side:
        observed = datetime.fromisoformat(book['observed_at'])
        previous_observation = datetime.fromisoformat(previous['observed_at'])
        if timedelta(0) < observed - previous_observation <= MAX_CONFIRMATION_GAP:
            state.update(status='LOCKED', notice='LOCKED', active_lock=dict(
                side=side, yes_price=probability, first_seen_at=previous['observed_at'], locked_at=now.isoformat()))
    return state


def collect(root, day, slot, *, clock=lambda: datetime.now(timezone.utc)):
    now = clock()
    if now.astimezone(ET).date().isoformat() != day or scheduled(now) != slot:
        return []
    root = Path(root)
    rows = []
    for event in WATCH:
        release = datetime.fromisoformat(event['release'])
        if not release - timedelta(days=10) <= now < release + timedelta(days=7):
            continue
        folder = root/'state/polymarket'/event['key']
        path = folder/day/(slot.replace(':', '-')+'.json')
        try:
            if path.exists():
                rows.append(read_seal(path)['payload'])
                continue
            prior_path = max((p for p in folder.glob('*/*.json') if p < path), default=None)
            previous = read_seal(prior_path)['payload']['facts'] if prior_path else {}
            if previous.get('status') == 'SETTLED':
                continue
            allowance = lambda: reserve(root, day, slot)
            if not allowance():
                continue
            market, = [m for m in event_markets(event['slug']) if m['condition_id'] == event['condition']]
            book = None
            if now < release and not market['closed'] and allowance():
                book = order_book(market['outcomes']['Yes'], market['condition_id'])
            finished = clock()
            if scheduled(finished) != slot or finished.astimezone(ET).date().isoformat() != day:
                continue
            # A fetch straddling the announcement supplies neither a pre-release quote nor a post-release result.
            if now < release <= finished:
                continue
            facts = observe(event, market, book, previous, finished)
            facts.update(label=event['label'], release_at=event['release'], official_calendar=event['official'],
                         checked_at=finished.isoformat())
            if book and 'observed_at' in facts:
                facts.update(spread=book['spread'], bid_size=book['bid_size_shares'], ask_size=book['ask_size_shares'])
            row = dict(id='expectation:B:'+event['key'], role='B', scope=['QQQ','SMH'],
                       kind='prediction_market_expectation', origin_id='polymarket:event:'+event['key'],
                       condition_id=market['condition_id'],
                       source_url=market['source_url'], as_of=facts.get('observed_at',finished.isoformat()),
                       available_at=finished.isoformat(), facts=facts)
            row['contract_rules_sha256'] = digest(market['rules'])
            seal(path, row)
            rows.append(row)
        except (OSError, ValueError, TypeError, KeyError):
            # The base report still runs. Never turn missing market data into a forecast.
            continue
    return rows
