"""Bounded report-only financial markets; politics needs a market transmission channel."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote

from etf.calendar import ET
from report_calendar import scheduled
from ledger import digest, read_seal, seal
from research.polymarket_budget import reserve
from research.polymarket import list_events, order_book
from research.polymarket_evidence import WATCH, MAX_SPREAD, book_quality


SLOTS = ('10:05', '12:30', '15:30')
MAX_CANDIDATES = 3
THEMES = {
    'chips': ('股市／AI与半导体', ('earnings', 'ai-bubble', 'stocks')),
    'policy': ('商品／市场政策', ('trade-war', 'gold', 'crude-oil')),
    'macro': ('宏观经济', ('inflation', 'fed', 'gdp')),
}
CHIP = re.compile(r'\b(?:semiconductor|chips?|nvidia|amd|tsmc|asml|broadcom|micron|intel|'
                  r'qualcomm|arm|cerebras|applied materials|lam research|kla|marvell|sk hynix|'
                  r'texas instruments|analog devices|cxmt)\b', re.I)
CHIP_EVENT = re.compile(r'\b(?:earnings|eps|revenue|guidance|exports?|restrictions?|licenses?|'
                        r'tariffs?|purchase|shipments?|production|supply|capacity)\b', re.I)
POLICY = re.compile(r'\b(?:tariffs?|trade (?:deal|agreement)|export controls?|sanctions?|'
                    r'embargo|government (?:shutdown|funding)|debt ceiling|debt default|'
                    r'corporate tax|capital gains tax|fiscal stimulus|russian (?:oil|diesel))\b', re.I)
MACRO = re.compile(r'\b(?:inflation|cpi|pce|gdp|recession|payrolls?|job openings|unemployment|'
                   r'fomc|federal reserve|fed (?:decision|rate|cut|hike|chair)|interest rates|'
                   r'treasury yields?|bond yields?|credit spreads?|dollar index)\b', re.I)
STOCK = re.compile(r'\b(?:stock markets?|stocks?|s&p\s*500|nasdaq|dow jones|qqq|voo|spy|smh|'
                   r'earnings|eps|revenue|guidance|ipo|buyback|market cap(?:italization)?|'
                   r'share price|stock price|artificial intelligence)\b',re.I)
AI_BUBBLE = re.compile(r'\b(?:ai|artificial intelligence|dot[- ]?com)\b.{0,60}\b(?:bubble|burst|crash|collapse)\b|'
                      r'\b(?:bubble|burst|crash|collapse)\b.{0,60}\b(?:ai|artificial intelligence)\b',re.I)
GOLD = re.compile(r'\b(?:gold|silver|bullion|precious metals?|gld)\b',re.I)
OIL = re.compile(r'\b(?:crude oil|oil prices?|oil production|oil supply|oil exports?|brent|wti|opec|'
                 r'natural gas|lng|strait of hormuz|russian diesel)\b',re.I)
OFF_TOPIC = re.compile(r'\b(?:nba|nfl|nhl|mlb|soccer|football|basketball|hockey|world cup|'
                       r'oscars?|grammy|emmy|celebrity|box office|reality show)\b',re.I)


def market_channels(theme, text):
    if OFF_TOPIC.search(text):
        return []
    if theme=='chips':
        return (['AI估值与科技风险'] if AI_BUBBLE.search(text) else
                ['股票盈利与估值'] if STOCK.search(text) or (CHIP.search(text) and CHIP_EVENT.search(text)) else [])
    if theme=='policy':
        return ([label for label,pattern in (('贵金属与避险',GOLD),('能源供给与通胀',OIL),
                                            ('贸易／财政／供给政策',POLICY)) if pattern.search(text)])
    return ['增长／通胀／利率与流动性'] if MACRO.search(text) else []


def candidates(theme, events, now, *, query=None):
    """Rank exact binary propositions using discovery metadata as hints."""
    curated = {event['slug'] for event in WATCH}
    matches = {}
    for event in events:
        slug = event.get('slug')
        if not slug or slug in curated or event.get('closed') or not event.get('active'):
            continue
        title = event.get('title','')
        for market in event.get('markets',[]):
            question = ' '.join(str(market.get('question') or '').split())
            text = f'{title} {question}'
            # A relevant event heading cannot smuggle an unrelated child proposition in.
            channels = market_channels(theme,question)
            relevant = channels and not OFF_TOPIC.search(text)
            if query=='ai-bubble' and not AI_BUBBLE.search(question):
                relevant = False
            if not question or not relevant or market.get('closed') or not market.get('active') or not market.get('enableOrderBook'):
                continue
            try:
                expires = datetime.fromisoformat(market['endDate'])
                condition = market['conditionId']
                labels = json.loads(market['outcomes'])
                tokens = json.loads(market['clobTokenIds'])
                rule = market['description']
                horizon = 1827 if AI_BUBBLE.search(question) else 120
                if not (expires.tzinfo and now < expires <= now+timedelta(days=horizon)
                        and re.fullmatch(r'0x[0-9a-f]{64}',condition)
                        and set(labels)=={'Yes','No'} and len(labels)==len(tokens)==2
                        and len(set(tokens))==2 and all(re.fullmatch(r'[0-9]{1,78}',t) for t in tokens)
                        and isinstance(rule,str) and rule.strip()):
                    continue
                spread = float(market['spread']) if market.get('spread') is not None else 1
                liquidity = float(market.get('liquidityClob') or market.get('liquidity') or 0)
                volume = float(market.get('volume24hr') or 0)
                if not all(isfinite(value) and value>=0 for value in (spread,liquidity,volume)):
                    continue
                matches.setdefault(condition,((spread<=MAX_SPREAD,liquidity,volume),dict(
                    condition=condition,token=tokens[labels.index('Yes')],expires=expires,
                    question=question[:180],rules=rule,slug=slug,market_channels=channels)))
            except (TypeError,ValueError,KeyError):
                continue
    return [market for _,market in sorted(matches.values(),key=lambda item:item[0],reverse=True)[:MAX_CANDIDATES]]


def discover(theme, events, now):
    return next(iter(candidates(theme,events,now)),None)


def collect(root, day, slot, *, clock=lambda: datetime.now(timezone.utc)):
    now = clock()
    if now.astimezone(ET).date().isoformat()!=day or scheduled(now)!=slot:
        return []
    root = Path(root)
    path = root/'state/polymarket/themes'/day/(slot.replace(':','-')+'.json')
    if path.exists():
        return read_seal(path)['payload']
    # Legacy windows keep their fixed tag; any other window (09:15, 15:50) rotates through the three
    # tags by weekday, morning first. Before 2026-12-09 the 15:50 window raised here and the three
    # themes were never collected.
    index = SLOTS.index(slot) if slot in SLOTS else (now.astimezone(ET).weekday()+(slot>='12:00'))%3

    def allowance():
        # Preserve one request for the batched taker-trade sample.
        return reserve(root,day,slot,keep=1)

    def discover_theme(theme):
        category, tags = THEMES[theme]
        tag = tags[index]
        if slot=='15:30' and theme=='macro' and now.astimezone(ET).weekday()%2:
            tag = 'jobs'
        facts = dict(label=category,category=category,notice=None,status='BUDGET_DEFERRED')
        row = dict(id='coverage:B:polymarket:'+theme,role='B',scope=['VOO','QQQ','SMH','TQQQ'],
                   kind='prediction_market_coverage',facts=facts)
        try:
            for source in (tag,'trade-war') if tag=='us-politics' else (tag,):
                if not allowance():
                    return row,[]
                markets = candidates(theme,list_events(source),now,query=source)
                if markets:
                    return row,markets
            facts['status']='NO_MATCHING_CONTRACT'
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            facts['status']='SOURCE_UNAVAILABLE'
        return row,[]

    def check_book(item):
        row,market = item
        facts = row['facts']
        facts['contracts_checked']=facts.get('contracts_checked',0)+1
        reasons=facts.setdefault('quality_reasons',[])
        try:
            book = order_book(market['token'],market['condition'],timeout=3)
            finished = clock()
            reason = book_quality(book,finished,market['expires'])
            if reason:
                reasons.append(reason)
                if facts['status']!='QUALITY_UNVERIFIED':
                    row['condition_id']=market['condition']
                    facts.update(status='QUALITY_UNVERIFIED',label=market['question'],checked_at=finished.isoformat())
                return row
            facts.pop('quality_reasons',None)
            facts.update(status='OBSERVATION_ONLY',label=market['question'],market_channels=market['market_channels'],checked_at=finished.isoformat(),
                         yes_price=book['midpoint'],observed_at=book['observed_at'],
                         spread=book['spread'],bid_size=book['bid_size_shares'],ask_size=book['ask_size_shares'])
            theme=row['id'].rsplit(':',1)[-1]
            return dict(row,id='expectation:B:theme:'+theme,kind='prediction_market_expectation',condition_id=market['condition'],
                        origin_id='polymarket:event:'+market['slug'],
                        source_url='https://polymarket.com/event/'+quote(market['slug'],safe=''),
                        as_of=book['observed_at'],available_at=finished.isoformat(),
                        contract_rules_sha256=digest(market['rules']))
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            reasons.append('BOOK_UNAVAILABLE')
            if facts['status']!='QUALITY_UNVERIFIED':
                facts['status']='SOURCE_UNAVAILABLE'
            return row

    with ThreadPoolExecutor(max_workers=len(THEMES)) as pool:
        discovered = list(pool.map(discover_theme,THEMES))
        rows = [row for row,_ in discovered]
        # All themes get a primary check before any theme spends a spare read.
        order = list(range(index,len(THEMES)))+list(range(index))
        for attempt in range(MAX_CANDIDATES):
            checks = {}
            for i in order:
                markets = discovered[i][1]
                if len(markets)<=attempt or rows[i]['facts']['status']=='OBSERVATION_ONLY':
                    continue
                if not allowance():
                    rows[i]['facts']['quote_budget_limited']=True
                    continue
                checks[i]=(rows[i],markets[attempt])
            if not checks:
                break
            for i,row in zip(checks,pool.map(check_book,checks.values()),strict=True):
                rows[i]=row
    finished = clock()
    if scheduled(finished)!=slot or finished.astimezone(ET).date().isoformat()!=day:
        return []
    # If two category feeds found the same event, keep one evidence record.
    origins = set()
    for row in rows:
        origin = row.get('origin_id')
        if origin in origins:
            row['kind']='prediction_market_coverage'
            row['id']='coverage:'+row['id']
            row['facts']=dict(label=row['facts']['label'],category=row['facts']['category'],
                              notice=None,status='COVERED_IN_OTHER_THEME')
        elif origin:
            origins.add(origin)
    seal(path,rows)
    return rows
