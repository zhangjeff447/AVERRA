"""公开新闻抓取（只读、只显示）。不用任何账户或密钥，不影响交易。

每 3 分钟读几条公开 RSS（CNBC、MarketWatch、美联储），每 10 分钟按持仓/名单读雅虎财经的个股新闻。
只留"有用"的：提到我们的标的（核心 QQQ/VOO/SMH、量化当月名单）或宏观关键词（美联储、利率、通胀、就业、关税等）。
新闻只在内存里，不写文件。"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

UA = 'Mozilla/5.0 (Macintosh) local-read-only-news-viewer'
FEEDS = [
    ('CNBC', 'https://www.cnbc.com/id/100003114/device/rss/rss.html'),
    ('CNBC 市场', 'https://www.cnbc.com/id/20910258/device/rss/rss.html'),
    ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
    ('美联储', 'https://www.federalreserve.gov/feeds/press_all.xml'),
]
YAHOO = 'https://feeds.finance.yahoo.com/rss/2.0/headline?s={s}&region=US&lang=en-US'
CORE = ('QQQ', 'VOO', 'SMH')
NAMES = {
    'QQQ': ['Nasdaq'], 'VOO': ['S&P 500', 'S&P'], 'SMH': ['semiconductor', 'chipmaker', 'chip stocks', 'Nvidia', 'Broadcom', 'TSMC'],
    'PANW': ['Palo Alto Networks'], 'AMGN': ['Amgen'], 'ABBV': ['AbbVie'], 'JNJ': ['Johnson & Johnson', 'J&J'],
    'LLY': ['Eli Lilly', 'Lilly'], 'NVDA': ['Nvidia'], 'AVGO': ['Broadcom'], 'AAPL': ['Apple'], 'MSFT': ['Microsoft'],
    'META': ['Meta Platforms'], 'GOOGL': ['Alphabet', 'Google'], 'AMZN': ['Amazon'], 'TSLA': ['Tesla'], 'AMD': ['AMD'],
}
MACRO = [('美联储', r'\b(Fed|FOMC|Powell|Federal Reserve)\b'), ('利率', r'\b(rate cuts?|rate hikes?|interest rates?|yields?|Treasur(y|ies))\b'),
         ('通胀', r'\b(inflation|CPI|PPI|PCE)\b'), ('就业', r'\b(jobs report|payrolls?|jobless|unemployment|labor market)\b'),
         ('经济', r'\b(GDP|recession|retail sales|consumer confidence)\b'), ('关税', r'\b(tariffs?|trade war)\b'),
         ('大盘', r'\b(stocks?|Dow|S&P 500|Nasdaq|Wall Street|market selloff|rally)\b'), ('财报', r'\b(earnings|guidance|quarterly results)\b')]
FED_KEEP = re.compile(r'FOMC|monetary|discount rate|Beige Book|minutes|economic projections|balance sheet', re.I)
MAX_BYTES = 2_000_000


def fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/rss+xml, application/xml, text/xml'})
    with urllib.request.urlopen(req, timeout=8) as r:
        body = r.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError('feed_too_large')
    return body


def parse(body):
    if b'<!DOCTYPE' in body[:4000] or b'<!ENTITY' in body:
        raise ValueError('feed_rejected')
    root = ET.fromstring(body)
    out = []
    for it in root.iter('item'):
        title = (it.findtext('title') or '').strip()
        link = (it.findtext('link') or '').strip()
        when = (it.findtext('pubDate') or '').strip()
        cat = (it.findtext('category') or '').strip()
        if not title or not link.startswith('https://') or not when:
            continue
        try:
            at = parsedate_to_datetime(when)
        except (TypeError, ValueError):
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        out.append(dict(title=title, link=link, at=at.astimezone(timezone.utc), category=cat))
    return out


def tags_for(title, symbols):
    tags = []
    for s in symbols:
        names = NAMES.get(s, [])
        if re.search(r'(?<![A-Za-z])' + re.escape(s) + r'(?![A-Za-z])', title) or any(re.search(r'\b' + re.escape(n) + r'\b', title, re.I) for n in names):
            tags.append(s)
    for label, pat in MACRO:
        if re.search(pat, title, re.I):
            tags.append(label)
    return tags


class NewsFeed:
    def __init__(self, symbols=lambda: [], fetch=fetch, clock=time.time, keep_days=3, limit=80, system=None):
        self.symbols, self.fetch, self.clock = symbols, fetch, clock
        self.system = system or (lambda: system_news())
        self.keep, self.limit = keep_days, limit
        self._lock = threading.Lock()
        self._items = {}
        self._status = {}
        self._rounds = 0
        self._last_yahoo = 0

    def _add(self, source, entries, syms, forced=None, initial=False):
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        added = 0
        for e in entries:
            if e['at'] < now - timedelta(days=self.keep) or e['at'] > now + timedelta(minutes=10):
                continue
            if source == '美联储' and not (FED_KEEP.search(e['title']) or 'Monetary' in e['category']):
                continue
            tags = tags_for(e['title'], syms)
            if forced and forced not in tags:
                tags.insert(0, forced)
            if not tags:
                continue
            if source == '美联储' and '美联储' not in tags:
                tags.insert(0, '美联储')
            key = hashlib.sha1(re.sub(r'\W+', ' ', e['title'].lower()).strip().encode()).hexdigest()[:12]
            with self._lock:
                if key in self._items:
                    old = self._items[key]
                    old['tags'] = list(dict.fromkeys(old['tags'] + tags))
                    continue
                self._items[key] = dict(id=key, title=e['title'], url=e['link'], source=source,
                                        published=e['at'].isoformat(), first_seen=now.isoformat(),
                                        initial=initial, tags=tags[:4])
                added += 1
        return added

    def refresh(self):
        initial = self._rounds == 0
        try:
            syms = list(dict.fromkeys(list(CORE) + [str(s).upper() for s in (self.symbols() or []) if s]))[:12]
        except Exception:
            syms = list(CORE)
        jobs = [(name, url, None) for name, url in FEEDS]
        if self.clock() - self._last_yahoo >= 600:
            self._last_yahoo = self.clock()
            jobs += [('雅虎财经', YAHOO.format(s=s), s) for s in syms if re.fullmatch(r'[A-Z.]{1,6}', s)]
        for name, url, forced in jobs:
            label = name if not forced else f'雅虎财经 {forced}'
            try:
                n = self._add(name, parse(self.fetch(url)), syms, forced, initial)
                with self._lock:
                    self._status[label] = dict(ok=True, at=datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(), added=n)
            except Exception as e:
                with self._lock:
                    self._status[label] = dict(ok=False, at=datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(), error=type(e).__name__)
        cutoff = datetime.fromtimestamp(self.clock(), timezone.utc) - timedelta(days=self.keep)
        with self._lock:
            for k in [k for k, v in self._items.items() if datetime.fromisoformat(v['published']) < cutoff]:
                del self._items[k]
            if len(self._items) > self.limit:
                for k in sorted(self._items, key=lambda k: self._items[k]['published'])[:len(self._items) - self.limit]:
                    del self._items[k]
        self._rounds += 1

    def snapshot(self):
        with self._lock:
            items = sorted(self._items.values(), key=lambda v: v['published'], reverse=True)
            status = dict(self._status)
        ok = [k for k, v in status.items() if v['ok']]
        try:
            system = self.system()
        except Exception:
            system = dict(items=[], slots=[], status='UNAVAILABLE')
        return dict(items=[dict(v) for v in items], sources=status, rounds=self._rounds,
                    status='PENDING' if not status else ('AVAILABLE' if ok else 'UNAVAILABLE'),
                    refresh_seconds=180, system=system)

    def start(self):
        def poll():
            while True:
                self.refresh()
                time.sleep(180)
        threading.Thread(target=poll, name='public-news-display-only', daemon=True).start()


# ---- 量化系统自己的新闻算法（主体） -------------------------------------------------
# 四方辩论报告服务（etf-duo-reporter）每个辩论时段用 research/news_evidence.py（官方来源）
# 和 research/breaking_news.py（moomoo 快讯）抓新闻、筛选，选中的写进当次辩论的 b-evidence.json
# （id 以 news: 开头）。这里只读这些已存下的结果，不自己去调 moomoo，不花辩论的额度。
from pathlib import Path as _Path
import json as _json

REPORTER = _Path.home() / '.codex/.chatgpt-projects/<PROJECT>/production/etf-duo-reporter'
SYSTEM_LABEL = {'OFFICIAL_POLICY_ANNOUNCEMENT': '美联储', 'OFFICIAL_ECONOMIC_RELEASE': '劳工统计局',
                'INDUSTRY_RELEASE': '半导体协会', 'OFFICIAL_REGULATORY_DOCUMENT': '联邦公报',
                'POLICY_REPORTING': 'PBS 政策', 'SYNDICATED_MARKET_NEWS': 'moomoo 快讯'}


def system_news(root=REPORTER, slots=6, keep_days=7, now=None):
    now = now or datetime.now(timezone.utc)
    files = sorted((_Path(root) / 'state/debate').glob('*/*/b-evidence.json'), key=lambda p: (p.parent.parent.name, p.parent.name))[-slots:]
    out, seen = {}, set()
    for f in reversed(files):                       # 新的时段优先
        try:
            rows = _json.loads(f.read_text())
            rows = rows.get('payload', rows) if isinstance(rows, dict) else rows
        except (OSError, ValueError):
            continue
        slot = f'{f.parent.parent.name} {f.parent.name.replace("-", ":")}'
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict) or not str(r.get('id', '')).startswith('news:'):
                continue
            facts = r.get('facts') or {}
            title, url = facts.get('title'), facts.get('url') or r.get('source_url')
            if not isinstance(title, str) or not title.strip() or not isinstance(url, str) or not url.startswith('https://') or url in seen:
                continue
            when = facts.get('published_at') or r.get('as_of')
            try:
                at = datetime.fromisoformat(when)
                if at.tzinfo is None:
                    at = at.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            if now - at > timedelta(days=keep_days):
                continue
            seen.add(url)
            key = 'sys-' + hashlib.sha1(url.encode()).hexdigest()[:12]
            out[key] = dict(id=key, title=title.strip()[:180], url=url, system=True,
                            source=SYSTEM_LABEL.get(facts.get('source_class'), facts.get('publisher') or '系统'),
                            published=at.astimezone(timezone.utc).isoformat(), fetched_at=r.get('available_at'),
                            slot=slot, excerpt=(facts.get('excerpt') or '')[:240],
                            tags=[s for s in (r.get('scope') or facts.get('queried_symbols') or []) if isinstance(s, str)][:3])
    items = sorted(out.values(), key=lambda v: v['published'], reverse=True)
    return dict(items=items, slots=[f'{p.parent.parent.name} {p.parent.name.replace("-", ":")}' for p in files][-2:],
                status='AVAILABLE' if files else 'UNAVAILABLE')
