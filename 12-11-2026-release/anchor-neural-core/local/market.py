"""Independent public QQQ quote for display only; never feeds the trading engine."""
from datetime import datetime, timezone
import json
import math
import threading
import time
import urllib.request

URL = 'https://query1.finance.yahoo.com/v8/finance/chart/QQQ?interval=1d&range=5d'
SOURCE = 'Yahoo Finance · public chart / regular market'


def parse_quote(body, now):
    chart = body['chart']
    if chart.get('error'):
        raise ValueError('market_response_invalid')
    meta = chart['result'][0]['meta']
    price, stamp = meta.get('regularMarketPrice'), meta.get('regularMarketTime')
    if (meta.get('symbol') != 'QQQ' or meta.get('currency') != 'USD'
            or type(price) not in (int, float) or not math.isfinite(price) or price <= 0
            or type(stamp) not in (int, float) or not math.isfinite(stamp)
            or stamp <= 0 or stamp > now + 60):
        raise ValueError('market_response_invalid')
    return {'price': price, 'price_as_of': datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            'fetched_at': datetime.fromtimestamp(now, timezone.utc).isoformat()}


def fetch_quote():
    request = urllib.request.Request(URL, headers={'User-Agent': 'ETF-Neural-Core/0.1 public-market-viewer',
                                                 'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


class MarketFeed:
    def __init__(self, fetch=fetch_quote, clock=time.time):
        self.fetch, self.clock = fetch, clock
        self._lock = threading.Lock()
        self._quote = None
        self._error = None

    def refresh(self):
        try:
            quote = parse_quote(self.fetch(), self.clock())
            with self._lock:
                if self._quote and quote['price_as_of'] < self._quote['price_as_of']:
                    raise ValueError('market_response_regressed')
                self._quote, self._error = quote, None
        except Exception:
            # Keep a previous quote explicitly stale; never substitute a strategy price.
            with self._lock:
                self._error = 'PUBLIC_QUOTE_UPDATE_FAILED'

    def snapshot(self):
        with self._lock:
            quote, error = self._quote, self._error
        age = self.clock() - datetime.fromisoformat(quote['fetched_at']).timestamp() if quote else None
        quote_age = self.clock() - datetime.fromisoformat(quote['price_as_of']).timestamp() if quote else None
        status = ('STALE' if error or age > 180 or quote_age > 4 * 86400 else 'AVAILABLE') if quote else ('UNAVAILABLE' if error else 'PENDING')
        return {'symbol': 'QQQ', 'currency': 'USD', 'source': SOURCE, 'source_url': URL,
                'kind': 'REGULAR_MARKET_QUOTE', 'realtime_guaranteed': False,
                'refresh_seconds': 60, 'status': status, 'error': error,
                'quote_age_seconds': quote_age,
                'price': quote['price'] if quote else None,
                'price_as_of': quote['price_as_of'] if quote else None,
                'fetched_at': quote['fetched_at'] if quote else None}

    def start(self):
        def poll():
            while True:
                self.refresh()
                time.sleep(60)
        threading.Thread(target=poll, name='public-qqq-display-only', daemon=True).start()
