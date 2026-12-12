"""Time-aligned, display-only inputs for the existing 15:30 QQQ alert."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import isfinite
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from option_sources import NEWS_ROUTES, access_token, request

SYMBOLS = ("QQQ", "SPY", "SMH", "NVDA", "AVGO", "AMD", "MSFT", "AAPL")
EVENT_TAGS = {"美联储", "利率", "通胀", "就业", "经济", "关税", "财报"}
BREAKING = re.compile(r"earnings|guidance|tariffs?|export controls?|sanctions?|inflation|payrolls?|consumer price index|"
                      r"producer price index|employment situation|\bCPI\b|\bPPI\b|\bPCE\b|"
                      r"\bFOMC\b|rate cuts?|rate hikes?|outage|merger|acquisition|ceasefire|\bFed\b|"
                      r"财报|业绩|关税|出口管制|通胀|加息|降息|停产|收购|制裁|非农|美联储", re.I)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def rss_fetch(url):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/rss+xml, application/xml"})
    with build_opener(NoRedirect()).open(req, timeout=3) as response:
        body = response.read(300001)
    if len(body) > 300000:
        raise ValueError("rss_too_large")
    return body


def rss_reader(reporter):
    module_path = reporter.parents[1]/"etf-neural-core/local/news.py"
    spec = spec_from_file_location("anchor_public_news_parser", module_path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def at_or_before(value, cutoff):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is not None and stamp <= cutoff else None
    except (TypeError, ValueError):
        return None


def news_item(title, url, publisher, published, observed, cutoff, tags):
    if not all(isinstance(value, str) for value in (title, url, publisher)):
        return None
    address = urlsplit(url)
    if address.scheme != "https" or not address.hostname or address.username or address.password:
        return None
    if not published or published > cutoff or cutoff-published > timedelta(hours=6):
        return None
    title = " ".join(title.split())[:160]
    targets = set(tags) & (set(SYMBOLS) | EVENT_TAGS | {"SOXX"})
    if not title or not targets or not BREAKING.search(title):
        return None
    return dict(title=title, source=" ".join(publisher.split())[:50], url=url,
                published_at=published.isoformat(), observed_at=observed.isoformat(), tags=sorted(targets),
                recent=cutoff-published<=timedelta(minutes=90))


def read_payload(path):
    envelope = json.loads(path.read_text())
    payload = envelope["payload"]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if sha256(raw).hexdigest() != envelope["sha256"]:
        raise ValueError("context_source_checksum_mismatch")
    return payload


def cached_moomoo(reporter, cutoff):
    """Reuse previously admitted read-only data, keeping its actual observation time."""
    date = cutoff.date().isoformat()
    folder = reporter/"state/news/moomoo"/date
    records = []
    reached = False
    for path in sorted(folder.glob("*/receipt.json")):
        try:
            payload = read_payload(path)
            if not at_or_before(payload["checked_at"], cutoff):
                continue
            for symbol, sample in payload["snapshots"].items():
                if symbol not in SYMBOLS:
                    continue
                observed = at_or_before(sample.get("available_at"), cutoff)
                if not observed:
                    continue
                reached = True
                for row in sample["records"]:
                    facts = row["facts"]
                    published = at_or_before(facts["published_at"], observed)
                    item = news_item(facts["title"], row["source_url"], "moomoo 快讯", published, observed, cutoff, (symbol,))
                    if item:
                        records.append(item)
        except (OSError, TypeError, KeyError, ValueError):
            continue
    return reached, records


def live_moomoo(reporter, cutoff, clock):
    from research.breaking_news import parse
    try:
        token = access_token(reporter/"state/moomoo/grant.json", clock())
    except (OSError, TypeError, KeyError, ValueError):
        return "UNAVAILABLE", []

    def read(symbol):
        try:
            payload, checksum = request(NEWS_ROUTES[symbol], token=token)
            now = clock()
            items = []
            for row in parse(payload, now, checksum):
                facts = row["facts"]
                stamp = at_or_before(facts["published_at"], cutoff)
                item = news_item(facts["title"], row["source_url"], "moomoo 快讯", stamp, now, cutoff, (symbol,))
                if item:
                    items.append(item)
            return True, items
        except (OSError, TypeError, KeyError, ValueError):
            return False, []

    with ThreadPoolExecutor(max_workers=len(NEWS_ROUTES)) as pool:
        results = list(pool.map(read, NEWS_ROUTES))
    successes = sum(ok for ok, _ in results)
    return ("OK" if successes==len(NEWS_ROUTES) else "PARTIAL" if successes else "UNAVAILABLE"), [
        row for _, rows in results for row in rows]


def news_context(reporter, cutoff, *, fetch=rss_fetch, clock=None):
    clock = clock or (lambda: datetime.now(cutoff.tzinfo))
    moomoo_ready, items = cached_moomoo(reporter, cutoff)
    statuses = {"moomoo 已采集快照": "OK" if moomoo_ready else "UNAVAILABLE"}
    try:
        reader = rss_reader(reporter)
    except (OSError, ImportError, AttributeError):
        reader = None
        statuses["公开 RSS"] = "UNAVAILABLE"
    sources = []
    if reader:
        sources = [(source, url, None) for source, url in reader.FEEDS if source != "MarketWatch"]
        sources.append(("美国劳工统计局", "https://www.bls.gov/feed/bls_latest.rss", None))
        sources += [(f"雅虎财经 {s}", reader.YAHOO.format(s=s), s) for s in ("NVDA", "AVGO")]

    def read(job):
        source, url, symbol = job
        try:
            articles = reader.parse(fetch(url))
            observed = clock()
            result = []
            for article in articles:
                tags = reader.tags_for(article["title"], SYMBOLS)
                if symbol:
                    tags.append(symbol)
                elif source in ("美联储", "美国劳工统计局"):
                    tags.append("美联储" if source == "美联储" else "经济")
                item = news_item(article["title"], article["link"], source, article["at"], observed, cutoff, tags)
                if item:
                    result.append(item)
            return source, "OK", result
        except (OSError, ValueError, TypeError, KeyError, SyntaxError):
            return source, "UNAVAILABLE", []

    with ThreadPoolExecutor(max_workers=len(sources)+1) as pool:
        moomoo = pool.submit(live_moomoo, reporter, cutoff, clock)
        for source, status, records in pool.map(read, sources):
            statuses[source] = status
            items.extend(records)
        try:
            statuses["moomoo 实时检查"], records = moomoo.result()
            items.extend(records)
        except (ImportError, OSError, TypeError, KeyError, ValueError):
            statuses["moomoo 实时检查"] = "UNAVAILABLE"
    seen = set()
    unique = []
    for row in sorted(items, key=lambda value: datetime.fromisoformat(value["published_at"]), reverse=True):
        title_key = re.sub(r"\W+", "", row["title"].casefold())
        link_key = urlsplit(row["url"])._replace(query="", fragment="").geturl()
        if title_key not in seen and link_key not in seen:
            unique.append(row)
            seen.update((title_key, link_key))
    live = [value for name, value in statuses.items() if name != "moomoo 已采集快照"]
    return dict(sources=statuses, items=unique[:8], status="OK" if "OK" in live or "PARTIAL" in live else
                "CACHED_ONLY" if moomoo_ready else "UNAVAILABLE")


def market_context(fetch, cutoff):
    begin = cutoff-timedelta(minutes=31)
    earlier, later = begin+timedelta(minutes=15), cutoff-timedelta(minutes=1)
    try:
        rows, hashes = fetch(SYMBOLS, begin, cutoff, adjustment="raw", timeframe="1Min")
    except (OSError, TypeError, KeyError, ValueError):
        return {"status": "UNAVAILABLE", "returns": {}}
    returns = {}
    for symbol in SYMBOLS:
        try:
            points = {}
            for row in rows.get(symbol, ()):
                stamp = datetime.fromisoformat(row["t"])
                if stamp in (begin, earlier, later):
                    if stamp in points:
                        raise ValueError("duplicate_market_minute")
                    price = float(row["c"])
                    if not isfinite(price) or price <= 0:
                        raise ValueError("invalid_market_price")
                    points[stamp] = price
            a,b,c = (points[key] for key in (begin, earlier, later))
            returns[symbol] = dict(whole=c/a-1, early=b/a-1, late=c/b-1)
        except (KeyError, TypeError, ValueError):
            continue
    return dict(status="OK" if len(returns)==len(SYMBOLS) else "PARTIAL" if returns else "UNAVAILABLE",
                returns=returns, data_sha256=hashes, source=getattr(fetch, "source", "Alpaca SIP"),
                from_at=begin.isoformat(), as_of=later.isoformat())


def prior_volatility(cutoff, folder=None):
    folder = folder or Path.home()/"averra-market-odds/state"
    for offset in range(1, 5):
        day = (cutoff.date()-timedelta(days=offset)).isoformat()
        try:
            odds = read_payload(folder/f"{day}.json")["odds"]
            if odds["as_of"] != day or not at_or_before(odds["sealed_at"], cutoff):
                continue
            result = {name: value for name in ("vix", "vxn")
                      if isinstance(value := odds.get(name), (int, float)) and isfinite(value) and value > 0}
            if result:
                return dict(as_of=day, **result)
        except (OSError, KeyError, ValueError, TypeError):
            continue
    return {}


def summary_lines(packet):
    news, market = packet["news"], packet["market"]
    headline = next((row for row in news["items"] if row["recent"]), None)
    if headline:
        when = datetime.fromisoformat(headline["published_at"]).astimezone(datetime.fromisoformat(packet["cutoff"]).tzinfo)
        lines = [f"尾盘新闻｜{when:%H:%M} {headline['source']} · {headline['title'][:105]}"]
    else:
        gap = {"UNAVAILABLE": "新闻源暂不可用", "CACHED_ONLY": "仅有早前快照"}.get(news["status"], "近90分钟未筛到相关快讯")
        lines = [f"尾盘新闻｜{gap}"]
    moves = market["returns"]
    if moves:
        fields = [f"{ticker} {moves[ticker]['whole']:+.2%}" for ticker in ("SMH", "NVDA", "AVGO", "AMD") if ticker in moves]
        if fields:
            lines.append("尾盘板块｜15:00–15:29 · " + " · ".join(fields) + f" · {market['source']}")
    if market["status"] == "UNAVAILABLE":
        lines.append("尾盘板块｜行情暂不可用")
    risk = packet["prior_volatility"]
    if risk:
        values = " · ".join(f"{name.upper()} {risk[name]:.2f}" for name in ("vix", "vxn") if name in risk)
        lines.append(f"尾盘宏观｜{risk['as_of'][5:]} 收盘 · {values}" + (" · 今天 FOMC" if packet["fomc_day"] else ""))
    elif packet["fomc_day"]:
        lines.append("尾盘宏观｜今天 FOMC")
    return lines


def context(reporter, decision, fetch):
    observed = datetime.fromisoformat(decision["observed_at"])
    cutoff = observed.replace(hour=15, minute=30, second=0, microsecond=0)
    with ThreadPoolExecutor(max_workers=2) as pool:
        headlines = pool.submit(news_context, reporter, cutoff)
        market = pool.submit(market_context, fetch, cutoff)
        record = dict(day=decision["day"], cutoff=cutoff.isoformat(), context_only=True,
                      fomc_day=decision.get("features", {}).get("fomc"), news=headlines.result(), market=market.result(),
                      prior_volatility=prior_volatility(cutoff))
    return dict(record, lines=summary_lines(record))
