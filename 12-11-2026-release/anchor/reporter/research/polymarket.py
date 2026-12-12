"""Public Polymarket data for ETF research. Prices are outcome-token prices."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


GAMMA = "https://gamma-api.polymarket.com/events"
SEARCH = "https://gamma-api.polymarket.com/public-search"
SEARCH_TERMS = {
    'earnings':'earnings', 'ai-bubble':'AI bubble', 'stocks':'stock market',
    'trade-war':'tariffs', 'gold':'gold', 'crude-oil':'crude oil',
    'inflation':'inflation', 'fed':'Fed', 'gdp':'GDP', 'jobs':'unemployment',
    'us-politics':'tariffs', 'sanctions':'sanctions',
}
HISTORY = "https://data-api.polymarket.com/v2/prices-history"
BOOK = "https://clob.polymarket.com/book"
TRADES = "https://data-api.polymarket.com/v2/trades"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(url, *, timeout=6, **params):
    if params:
        url += "?" + urlencode(params)
    request = Request(url, headers={
        "Accept": "application/json",
        "User-Agent": "Averra-ETF-Research/1.0",
    }, method="GET")
    with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
        body = response.read(750_001)
    if len(body) > 750_000:
        raise ValueError("polymarket_response_too_large")
    return json.loads(body)


def event_markets(slug):
    """Read contract rules and token identities for an explicit event slug."""
    event = _get(GAMMA + "/slug/" + quote(slug, safe=""))
    if event["slug"] != slug:
        raise ValueError("polymarket_event_mismatch")
    markets = []
    for market in event["markets"]:
        # Gamma sends these two arrays as JSON strings.
        labels = json.loads(market["outcomes"])
        tokens = json.loads(market["clobTokenIds"])
        if not isinstance(labels, list) or not isinstance(tokens, list) or not labels:
            raise ValueError("polymarket_invalid_outcomes")
        outcomes = dict(zip(labels, tokens, strict=True))
        if len(outcomes) != len(labels) or len(set(tokens)) != len(tokens):
            raise ValueError("polymarket_duplicate_outcome")
        settled = None
        if market["closed"] and market.get("umaResolutionStatus") == "resolved":
            prices = [_price(price) for price in json.loads(market["outcomePrices"])]
            if len(prices) == len(labels) and prices.count(1) == 1 and prices.count(0) == len(labels) - 1:
                settled = labels[prices.index(1)]
        markets.append({
            "origin_id": f"polymarket:{market['conditionId']}",
            "condition_id": market["conditionId"],
            "slug": market["slug"],
            "question": market["question"],
            "rules": market["description"],
            "resolution_source": market.get("resolutionSource") or None,
            "market_end_at": market.get("endDate"),  # Separate from official release time.
            "closed": market["closed"],
            "settled_outcome": settled,
            "outcomes": outcomes,
            "source_url": f"https://polymarket.com/event/{quote(slug, safe='')}",
        })
    return markets


def list_events(tag):
    """One bounded financial-topic search, charged as one existing budget read."""
    data = _get(SEARCH, timeout=3, q=SEARCH_TERMS[tag], events_status="active",
                keep_closed_markets=0, search_profiles="false", search_tags="false",
                limit_per_type=3 if tag=='ai-bubble' else 10, page=1)
    rows = data.get('events') or [] if isinstance(data,dict) else None
    if not isinstance(rows, list):
        raise ValueError("polymarket_invalid_event_list")
    return rows


def recent_taker_trades(conditions):
    """Bounded newest-first public fills, counted on their taker side only."""
    return _get(TRADES, timeout=3, condition=",".join(conditions), taker_only="true", limit=200)


def _price(value):
    try:
        price = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("polymarket_invalid_price") from error
    if not price.is_finite() or not 0 <= price <= 1:
        raise ValueError("polymarket_invalid_price")
    return price


def price_as_of(token_id, cutoff):
    """Read one point at or before a timezone-aware cutoff. None means missing."""
    if cutoff.utcoffset() is None or cutoff > datetime.now(timezone.utc):
        raise ValueError("polymarket_invalid_cutoff")
    boundary = int(cutoff.timestamp())
    rows = _get(HISTORY, token_id=token_id, as_of=boundary)["data"]
    if not rows:
        return None
    row, = rows
    timestamp, resolution = row["timestamp"], row["resolution_seconds"]
    if type(timestamp) is not int or not 0 < timestamp <= boundary:
        raise ValueError("polymarket_invalid_observation_time")
    if type(resolution) is not int or resolution < 0:
        raise ValueError("polymarket_invalid_resolution")
    return {
        "token_id": token_id,
        "requested_as_of": cutoff.astimezone(timezone.utc).isoformat(),
        "observed_at": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
        "price": float(_price(row["price"])),
        "resolution_seconds": resolution,
        "precision": "BUCKETED" if resolution else "UNBUCKETED",
    }


def order_book(token_id, condition_id, *, timeout=6):
    """Read the current top of book, with quote sizes in shares."""
    try:
        book = _get(BOOK, token_id=token_id, timeout=timeout)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    if book["asset_id"] != token_id or book["market"] != condition_id:
        raise ValueError("polymarket_order_book_mismatch")
    fetched_at = datetime.now(timezone.utc)
    observed_at = datetime.fromtimestamp(int(book["timestamp"]) / 1_000, timezone.utc)
    if observed_at > fetched_at:
        raise ValueError("polymarket_future_order_book")
    bid = max(book["bids"], key=lambda level: _price(level["price"]), default=None)
    ask = min(book["asks"], key=lambda level: _price(level["price"]), default=None)
    bid_price = _price(bid["price"]) if bid else None
    ask_price = _price(ask["price"]) if ask else None
    bid_size = float(bid["size"]) if bid else None
    ask_size = float(ask["size"]) if ask else None
    if any(size is not None and not 0 < size < float("inf") for size in (bid_size, ask_size)):
        raise ValueError("polymarket_invalid_quote_size")
    spread = midpoint = None
    if bid_price is not None and ask_price is not None:
        if bid_price > ask_price:
            raise ValueError("polymarket_crossed_order_book")
        spread = float(ask_price - bid_price)
        midpoint = float((bid_price + ask_price) / 2)
    return {
        "condition_id": condition_id,
        "token_id": token_id,
        "observed_at": observed_at.isoformat(),
        "fetched_at": fetched_at.isoformat(),
        "best_bid": float(bid_price) if bid_price is not None else None,
        "best_ask": float(ask_price) if ask_price is not None else None,
        "bid_size_shares": bid_size,
        "ask_size_shares": ask_size,
        "spread": spread,
        "midpoint": midpoint,
    }
