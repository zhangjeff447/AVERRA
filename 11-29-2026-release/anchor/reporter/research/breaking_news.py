"""Read-only moomoo headlines for the scheduled ETF debate."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from etf.calendar import ET
from report_calendar import scheduled
from ledger import read_seal, seal
from research.moomoo_evidence import NEWS_ROUTE, fetch, token
from research.news_evidence import clean, reserve


FUNDS=('QQQ','SMH')
MAX_REQUESTS=6
MAX_AGE=timedelta(hours=72)
TICKER=re.compile(r'[A-Z]{1,5}')
ITEM_LINK=re.compile(r'https://news\.futunn\.com/(?:flash|post)/[0-9]+')
EVENT=re.compile(r'\b(?:earnings|guidance|profit warning|export controls?|sanctions?|tariffs?|'
    r'government shutdown|rate (?:cut|hike)|merger|acquisition|outage|cyberattack|'
    r'capital expenditures?|capex|compute contracts?|supply disruption)\b|'
    r'公布财报|发布财报|业绩指引|营收指引|盈利预警|出口管制|禁运|关税|政府停摆|'
    r'美联储.{0,12}(?:决议|宣布|加息|降息)|并购|收购|停产|中断|网络攻击|资本开支|'
    r'计算合约|算力合同|AI 推理网络',re.I)
COMMENTARY=re.compile(r'\b(?:buy the dip|fire-sale prices|price target)\b|抄底|华尔街高呼|策略师|财报成绩单',re.I)


def watchlist(holdings):
    watch={s:([s],0) for s in FUNDS}
    for record in holdings:
        for company in record['facts']['companies']:
            symbol=next((s for s in company['symbols'] if TICKER.fullmatch(s)),None)
            if symbol:
                scopes,weight=watch.get(symbol,([],0))
                weights=company['weights_pct']
                watch[symbol]=(sorted(set(scopes)|set(weights)),max(weight,*weights.values()))
    return watch


def parse(body, received, checksum):
    if body.get('ret_code')!=0 or not isinstance(body['data']['items'],list):
        raise ValueError('moomoo_news_unavailable')
    result=[]
    for row in body['data']['items'][:5]:
        if not isinstance(row,dict) or row.get('news_type') not in ('FLASH','POST'):
            continue
        article=str(row.get('news_id',''))
        stamp=str(row.get('publish_time',''))
        url=row.get('url')
        if (not re.fullmatch(r'[0-9]{1,20}',article) or not re.fullmatch(r'[0-9]{13}',stamp)
                or not isinstance(url,str) or not ITEM_LINK.fullmatch(url)):
            continue
        published=datetime.fromtimestamp(int(stamp)/1000,timezone.utc)
        if not timedelta(0)<=received-published<=MAX_AGE:
            continue
        title=clean(str(row.get('title') or ''))[:150]
        if not EVENT.search(title) or COMMENTARY.search(title):
            continue
        publisher=clean(str(row.get('source') or ''))[:60]
        if publisher:
            result.append(dict(id='news:B:moomoo:'+article,role='B',kind='dated_news_context',
                origin_id='publisher:'+('moomoo' if publisher in ('快讯','富途资讯') else publisher.casefold()),
                source_url=url,as_of=published.date().isoformat(),available_at=received.isoformat(),
                raw_sha256=checksum,untrusted_source_content=True,
                facts=dict(title=title,excerpt=clean(str(row.get('abstract') or ''))[:140],publisher=publisher,
                    source_class='SYNDICATED_MARKET_NEWS',published_at=published.isoformat())))
    return result


def collect(root, day, slot, holdings, *, clock=lambda:datetime.now(timezone.utc), getter=fetch):
    now=clock()
    if now.astimezone(ET).date().isoformat()!=day or scheduled(now)!=slot:
        return [],'OUTSIDE_WINDOW'
    root=Path(root)
    folder=root/'state/news/moomoo'/day/slot.replace(':','-')
    try:
        folder.mkdir(parents=True,mode=0o700)
    except FileExistsError:
        return [],'ALREADY_CHECKED'
    watch=watchlist(holdings)
    attempted={}
    snapshots={}
    for earlier in sorted(folder.parent.glob('*/receipt.json')):
        if earlier.parent.name>=folder.name:
            continue
        try:
            receipt=read_seal(earlier)['payload']
            if datetime.fromisoformat(receipt['checked_at'])>now:
                continue
            attempted.update({s:earlier.parent.name for s in receipt['attempted']})
            snapshots.update(receipt['snapshots'])
        except (OSError,KeyError,TypeError,ValueError):
            continue
    companies=sorted((s for s in watch if s not in FUNDS),key=lambda s:(attempted.get(s,''),-watch[s][1],s))
    requested=[*FUNDS,*companies][:MAX_REQUESTS]
    try:
        access=token(root/'state/moomoo/grant.json',now)
    except (OSError,KeyError,TypeError,ValueError):
        access=None
    allowance=reserve(root/'engine/state/shadow.sqlite',day,len(requested)) if access else 0
    selected=requested[:allowance]

    def read(symbol):
        try:
            body,checksum=getter(f'{NEWS_ROUTE}?code=US.{symbol}&page_size=5',token=access)
            received=clock()
            return dict(available_at=received.isoformat(),sha256=checksum,records=parse(body,received,checksum))
        except (OSError,ValueError,TypeError,AttributeError,KeyError,OverflowError):
            return None

    current={}
    if selected:
        with ThreadPoolExecutor(max_workers=len(selected)) as pool:
            current={s:sample for s,sample in zip(selected,pool.map(read,selected)) if sample is not None}
    seal(folder/'receipt.json',dict(checked_at=clock().isoformat(),attempted=selected,snapshots=current))
    snapshots.update(current)
    events={}
    titles={}
    cutoff=clock()
    for symbol in sorted(watch.keys() & snapshots.keys()):
        for row in snapshots[symbol]['records']:
            if not timedelta(0)<=cutoff-datetime.fromisoformat(row['facts']['published_at'])<=MAX_AGE:
                continue
            title=re.sub(r'[^\w]+','',row['facts']['title'].casefold())
            key=titles.setdefault(title,row['id'])
            event=events.setdefault(key,dict(row,scope=[],facts=dict(row['facts'],queried_symbols=[])))
            event['scope']=sorted(set(event['scope'])|set(watch[symbol][0]))
            event['facts']['queried_symbols'].append(symbol)
    newest=sorted(events.values(),key=lambda row:(row['facts']['published_at'],row['id']),reverse=True)
    evidence=[]
    for fund in FUNDS:
        item=next((row for row in newest if fund in row['scope']),None)
        if item and item not in evidence:
            evidence.append(item)
    if len(evidence)==1:
        evidence.extend([row for row in newest if row not in evidence][:1])
    if current:
        return evidence,'READY' if len(current)==len(requested) else 'READY_PARTIAL'
    if evidence:
        return evidence,'CACHED_REFRESH_FAILED' if selected else 'CACHED_BUDGET'
    return [],'BUDGET_RESERVED_FOR_CORE' if access and not allowance else 'UNAVAILABLE'
