"""Bounded, report-only news evidence admitted before the independent debate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from etf.calendar import ET
from report_calendar import scheduled
from valuation_refresh import atomic_json

SOURCES = {
    'politics': ('https://www.pbs.org/newshour/feeds/rss/politics', 'POLICY_REPORTING', 5),
    'bls': ('https://www.bls.gov/feed/bls_latest.rss', 'OFFICIAL_ECONOMIC_RELEASE', 7),
    'fed': ('https://www.federalreserve.gov/feeds/press_monetary.xml', 'OFFICIAL_POLICY_ANNOUNCEMENT', 35),
    'chips': ('https://www.semiconductors.org/wp-json/wp/v2/posts?search=global%20semiconductor%20sales'
              '&per_page=3&orderby=date&order=desc&_fields=date_gmt,link,title,content', 'INDUSTRY_RELEASE', 40),
    'federal-register': ('https://www.federalregister.gov/api/v1/documents.json?'+urlencode([
        ('conditions[term]','semiconductor'),('order','newest'),('per_page','8'),
        *(('fields[]',field) for field in ('title','html_url','publication_date','type','abstract','effective_on'))
    ]), 'OFFICIAL_REGULATORY_DOCUMENT', 14),
}
POLICY_TERMS = re.compile(r'\b(?:data[ -]cent(?:er|re)s?|semiconductors?|export controls?|tariffs?|'
                          r'trade restrictions?|chip export|electricity grid|artificial intelligence|'
                          r'control of congress|government shutdown|spending bill|DRAM)\b', re.I)
BLS_LABELS = ('Consumer Price Index (CPI)', 'Unemployment Rate', 'Payroll Employment', 'Average Hourly Earnings')


class DenyRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url):
    request = Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (compatible; Averra Research Reader/1.0)',
        'Accept': 'application/rss+xml,application/xml,application/json,text/xml',
    })
    with build_opener(DenyRedirect()).open(request, timeout=4) as response:
        raw = response.read(300001)
    if len(raw) > 300000:
        raise ValueError('news_feed_too_large')
    return raw


def clean(value):
    return ' '.join(unescape(re.sub(r'<[^>]*>', ' ', value)).split())


def parse(source, raw, cutoff):
    url, source_class, age_days = SOURCES[source]
    regulatory={}
    if source == 'federal-register':
        rows=[]
        for item in json.loads(raw)['results']:
            title=item.get('title')
            link=item.get('html_url')
            if not isinstance(title,str) or not isinstance(link,str) or not POLICY_TERMS.search(title):
                continue
            # Date-only publications are eligible only after that full ET day.
            publication=date.fromisoformat(item['publication_date'])
            published=datetime.combine(publication,time.max,ET)
            effective=item.get('effective_on')
            regulatory[link]=dict(document_type=item['type'],publication_date=publication.isoformat(),
                effective_date=date.fromisoformat(effective).isoformat() if effective else None,
                time_precision='DATE_ONLY_CONSERVATIVE_END_OF_DAY')
            rows.append((title,link,published,item.get('abstract') or ''))
    elif source == 'chips':
        rows = [(r['title']['rendered'],r['link'],datetime.fromisoformat(r['date_gmt']+'+00:00'),
                 r['content']['rendered']) for r in json.loads(raw)]
    else:
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
            raise ValueError('news_xml_declaration_rejected')
        items = ElementTree.fromstring(raw).findall('./channel/item')
        if not items:
            raise ValueError('news_feed_has_no_items')
        rows=[]
        for item in items:
            try:
                rows.append((item.findtext('title'),item.findtext('link'),
                             parsedate_to_datetime(item.findtext('pubDate')),item.findtext('description') or ''))
            except (TypeError,ValueError):
                continue
    selected=[]
    seen=set()
    for title,link,published,content in sorted(
            (r for r in rows if r[2].tzinfo is not None),key=lambda r:r[2],reverse=True):
        if not isinstance(title,str) or not isinstance(link,str):
            continue
        parsed = urlparse(link)
        if (parsed.scheme!='https' or parsed.netloc!=urlparse(url).netloc
                or not timedelta(0)<=cutoff-published<=timedelta(days=age_days) or link in seen):
            continue
        title=clean(title)
        excerpt=clean(content)
        if source=='politics' and not POLICY_TERMS.search(title+' '+excerpt):
            continue
        if source=='fed' and 'FOMC' not in title:
            continue
        if source=='chips' and not re.search(r'global semiconductor sales',excerpt,re.I):
            continue
        if source=='bls':
            values=[clean(part) for part in re.findall(r'<p\b[^>]*>(.*?)</p>',content,re.I|re.S)]
            excerpt=' · '.join(v.split('News Release',1)[0].strip() for v in values
                               if v.startswith(BLS_LABELS))
            if not excerpt:
                continue
            excerpt=excerpt.replace('Consumer Price Index (CPI):','Consumer Price Index (CPI), monthly change:',1)
        if not title:
            continue
        seen.add(link)
        selected.append(dict(title=title[:180],url=link,published_at=published.astimezone(timezone.utc).isoformat(),
                             source_class=source_class,excerpt=excerpt[:460],**regulatory.get(link,{})))
        if len(selected)>=(2 if source=='politics' else 1):
            break
    return selected


def reserve(database, day, requested=len(SOURCES), *, provider='news'):
    # Use the existing aggregate cap, retaining six slots for peer-requested evidence.
    with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=rw',uri=True,timeout=1)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        total=db.execute('SELECT COALESCE(sum(n),0) FROM network WHERE day=?',(day,)).fetchone()[0]
        count=min(requested,max(0,26-total))
        if count:
            db.execute("INSERT INTO network VALUES(?,?,?) ON CONFLICT(day,provider) DO UPDATE SET n=n+excluded.n",
                       (day,provider,count))
    return count


def collect(root, day, slot, *, clock=lambda:datetime.now(timezone.utc), getter=fetch):
    now=clock()
    if now.astimezone(ET).date().isoformat()!=day or scheduled(now)!=slot:
        return [], {}
    folder=Path(root)/'state/news'/day/slot.replace(':','-')
    folder.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        return [], {source:'ALREADY_CHECKED' for source in SOURCES}
    def cached(source):
        for previous in sorted(folder.parent.iterdir(),reverse=True):
            if previous.name>=folder.name:
                continue
            try:
                receipt=json.loads((previous/(source+'.receipt.json')).read_text())
                raw=(previous/(source+'.raw')).read_bytes()
                received=datetime.fromisoformat(receipt['available_at'])
                if (not received<=now or received.astimezone(ET).date().isoformat()!=day
                        or sha256(raw).hexdigest()!=receipt['sha256']):
                    continue
                return raw,received
            except (OSError,ValueError,TypeError,KeyError):
                continue
        return None

    saved={s:cached(s) for s in SOURCES}
    due=sorted((s for s in SOURCES if not saved[s] or now-saved[s][1]>=timedelta(hours=2 if s=='politics' else 3)),
               key=lambda s:saved[s] is not None)
    count=reserve(Path(root)/'engine/state/shadow.sqlite',day,len(due))
    allowed=set(due[:count])

    def read(source):
        url, _, age_days = SOURCES[source]
        sample=saved[source]
        status='CACHED'
        if source in allowed:
            try:
                raw=getter(url)
                received=clock()
                parse(source,raw,received)
                (folder/(source+'.raw')).write_bytes(raw)
                atomic_json(folder/(source+'.receipt.json'),dict(
                    available_at=received.isoformat(),sha256=sha256(raw).hexdigest()))
                sample=(raw,received)
                status='READY'
            except (OSError,ValueError,KeyError,TypeError,ElementTree.ParseError):
                status='CACHED_REFRESH_FAILED' if sample else 'UNAVAILABLE'
        elif source in due:
            status='CACHED_BUDGET' if sample else 'BUDGET_RESERVED_FOR_CORE'
        if not sample:
            return source,[],status
        raw,received=sample
        try:
            events=[event for event in parse(source,raw,received) if
                    max(now,received)-datetime.fromisoformat(event['published_at'])<=timedelta(days=age_days)]
            fingerprint=sha256(raw).hexdigest()
            records=[dict(id=f'news:B:{source}:{sha256(e["url"].encode()).hexdigest()[:12]}',
                role='B',kind='dated_news_context',scope=['QQQ','SMH','TQQQ'],
                origin_id='news:'+urlparse(url).hostname,raw_sha256=fingerprint,
                as_of=e['published_at'][:10],available_at=received.isoformat(),source_url=e['url'],
                untrusted_source_content=True,facts=e) for e in events]
            return source,records,status if records else 'NO_RELEVANT_ITEM' if status=='READY' else status+'_NO_RELEVANT_ITEM'
        except (ValueError,KeyError,TypeError,ElementTree.ParseError):
            return source,[],'UNAVAILABLE'

    statuses={}
    evidence=[]
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        for source,records,status in pool.map(read,SOURCES):
            statuses[source]=status
            evidence.extend(records)
    return evidence,statuses
