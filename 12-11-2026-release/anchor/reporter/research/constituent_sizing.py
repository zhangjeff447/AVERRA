"""Prepare an immutable daily sizing receipt from public data, without broker or model access."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3
from urllib.parse import urlencode
from xml.etree import ElementTree

import requests
from etf.calendar import ET, exchange, previous_session
from research.holdings_technicals import completed_bars, daily_bars, fetch, indicators
from research.holdings_focus import issuer_identity, issuer_rows
from research.ledger import seal

RULE = 'SEC_TOP10_DAILY_WEEKLY_HALF_V1'
FUNDS = ('QQQ','SMH')
START = '2015-02-01'
QQQ_INDEX = 'https://data.sec.gov/submissions/CIK0001067839.json'
SMH_INDEX = 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=S000034411&type=NPORT-P&count=100&output=atom'
CUSIPS = dict(zip(
    '00724F101 007903107 02079K305 02079K107 023135106 032654105 037833100 038222105 11135F101 17275R102 20030N101 22160K105 30303M102 458140100 482480100 512807306 512807108 595112103 594918104 64110L106 67066G104 69608A108 70450Y103 713448108 747525103 874039100 88160R101 882508104 931142103'.split(),
    'ADBE AMD GOOGL GOOG AMZN ADI AAPL AMAT AVGO CSCO CMCSA COST META INTC KLAC LRCX LRCX MU MSFT NFLX NVDA PLTR PYPL PEP QCOM TSM TSLA TXN WMT'.split()))
FOREIGN = {'ASML Holding NV':'ASML','NXP Semiconductors NV':'NXPI'}


def sec_get(url):
    with requests.get(url, headers={'User-Agent':'Averra ETF public research research@averra.ai'},
                      timeout=(3,6), allow_redirects=False) as response:
        if response.status_code!=200 or len(response.content)>1_000_000:
            raise ValueError('sec_source_unavailable')
        return response.content


def filing(fund, day, reference, names, getter):
    if fund=='QQQ':
        source = json.loads(getter(QQQ_INDEX))['filings']['recent']
        entries = [(source['acceptanceDateTime'][i],source['reportDate'][i],source['accessionNumber'][i].replace('-',''))
                   for i,form in enumerate(source['form']) if form=='NPORT-P']
    else:
        feed = ElementTree.fromstring(getter(SMH_INDEX))
        entries = []
        for entry in feed.findall('{*}entry'):
            link = entry.find('{*}link').attrib['href']
            accession = re.fullmatch(r'https://www\.sec\.gov/Archives/edgar/data/1137360/(\d{18})/[^/]+-index\.htm',link)
            if accession:
                entries.append((entry.findtext('{*}updated'),'',accession.group(1)))
    entries = [(datetime.fromisoformat(a.replace('Z','+00:00')),report,number) for a,report,number in entries]
    accepted, reported, number = max((row for row in entries if row[0].tzinfo is not None
        and row[0].astimezone(ET).date().isoformat()<day and row[1]<=reference),
        key=lambda row:(row[1],row[0]))
    cik = {'QQQ':'1067839','SMH':'1137360'}[fund]
    if not re.fullmatch(r'\d{18}',number):
        raise ValueError('sec_accession_invalid')
    url = 'https://www.sec.gov/Archives/edgar/data/'+cik+'/'+number+'/primary_doc.xml'
    raw = getter(url)
    doc = ElementTree.fromstring(raw)
    report = doc.findtext('.//{*}repPdDate')
    if (doc.findtext('.//{*}regCik').lstrip('0')!=cik or report>reference or
            (reported and report!=reported) or
            (fund=='SMH' and doc.findtext('.//{*}seriesId')!='S000034411')):
        raise ValueError('sec_fund_or_date_mismatch')
    groups = {}
    for row in doc.findall('.//{*}invstOrSec'):
        if row.findtext('{*}assetCat')!='EC' or row.findtext('{*}payoffProfile')!='Long':
            continue
        name = row.findtext('{*}name').strip()
        cusip = row.findtext('{*}cusip')
        lei = row.findtext('{*}lei')
        group = lei if lei and lei!='N/A' else name.casefold()
        ticker = CUSIPS.get(cusip) or (FOREIGN.get(name) if cusip=='000000000' else None)
        known = names.get(issuer_identity(name),set())
        if ticker is None and len(known)==1:
            ticker = next(iter(known))
        groups.setdefault(group,[]).append((ticker,float(row.findtext('{*}pctVal'))))
    if not 94<=sum(w for group in groups.values() for _,w in group)<=102:
        raise ValueError('sec_holdings_incomplete')
    top = sorted(groups.values(),key=lambda group:-sum(w for _,w in group))[:10]
    if len(top)!=10 or any(ticker is None or weight<=0 for group in top for ticker,weight in group):
        raise ValueError('sec_top10_unmapped')
    return dict(report=report,accepted=accepted.isoformat(),source_url=url,raw_sha256=sha256(raw).hexdigest(),top=top)


def prepare(root, day, *, clock=lambda:datetime.now(timezone.utc), sec=sec_get, prices=fetch, partial=False):
    root = Path(root)
    folder = root/'state/constituent-sizing'
    path = folder/(day+'.json')
    if path.exists():
        return dict(status='ALREADY_PREPARED',day=day)
    reference = previous_session(day)
    now = clock()
    deadline = datetime.combine(datetime.fromisoformat(day).date(),time(9,55),ET)
    if not exchange().session_close(reference).to_pydatetime()<=now<=deadline:
        return dict(status='OUTSIDE_PREPARATION_WINDOW',day=day)
    try:
        official = issuer_rows(root,datetime.fromisoformat(reference).date(),now,day)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        official = {}
    names = {}
    for snapshot in official.values():
        for row in snapshot['source_positions']:
            if row['equity'] and re.fullmatch(r'[A-Z][A-Z0-9.-]{0,9}',row['symbol']):
                names.setdefault(issuer_identity(row['name']),set()).add(row['symbol'])
    def source(fund):
        try:
            return filing(fund,day,reference,names,sec)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ElementTree.ParseError) as error:
            return dict(error=type(error).__name__)
    with ThreadPoolExecutor(max_workers=2) as pool:
        holdings = dict(zip(FUNDS,pool.map(source,FUNDS)))
    representatives, fund_groups = {}, {}
    for fund,row in holdings.items():
        if 'top' not in row:
            continue
        fund_groups[fund] = []
        for group in row['top']:
            issuer = 'ALPHABET' if any(t in ('GOOG','GOOGL') for t,_ in group) else group[0][0]
            fund_groups[fund].append((issuer,sum(w for _,w in group)))
            reps = representatives.setdefault(issuer,{})
            for t,w in group:
                reps[t] = reps.get(t,0)+w
    tickers = {issuer:min(weights,key=lambda t:(-weights[t],t)) for issuer,weights in representatives.items()}
    start_at = datetime.combine(datetime.fromisoformat(START).date(),time.min,ET)
    end_at = datetime.combine(datetime.fromisoformat(reference).date()+timedelta(days=1),time.min,ET)
    query = urlencode(dict(period1=int(start_at.timestamp()),period2=int(end_at.timestamp()),interval='1d'))
    def chart(ticker):
        url = 'https://query1.finance.yahoo.com/v8/finance/chart/'+ticker+'?'+query
        try:
            raw = prices(url)
            daily = daily_bars(json.loads(raw),ticker,reference,START)
            d,w = indicators(daily),indicators(completed_bars(daily,'weekly'))
            if d and w:
                return dict(daily=d['trend'],weekly=w['trend'],daily_end=d['end'],weekly_end=w['end'],
                            url=url,raw_sha256=sha256(raw).hexdigest())
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
            pass
        return None
    unique = sorted(set(tickers.values()))
    with ThreadPoolExecutor(max_workers=8) as pool:
        charts = dict(zip(unique,pool.map(chart,unique)))
    funds = {}
    for fund,groups in fund_groups.items():
        if len({issuer for issuer,_ in groups})!=10 or not all(charts[tickers[issuer]] for issuer,_ in groups):
            continue
        funds[fund] = dict(**{k:v for k,v in holdings[fund].items() if k!='top'},coverage=10,
            weight=sum(w for _,w in groups),
            daily_down=sum(w for issuer,w in groups if charts[tickers[issuer]]['daily']=='DOWN'),
            weekly_down=sum(w for issuer,w in groups if charts[tickers[issuer]]['weekly']=='DOWN'),
            components=[dict(ticker=tickers[issuer],weight=w) for issuer,w in groups])
    stamp = clock()
    status = 'READY' if len(funds)==2 else 'PARTIAL' if funds else 'UNAVAILABLE'
    if stamp<=deadline and (len(funds)==2 or partial and funds):
        try:
            seal(path,dict(rule=RULE,decision_day=day,reference=reference,prepared_at=stamp.isoformat(),
                           funds=funds,charts=charts))
        except FileExistsError:
            return dict(status='ALREADY_PREPARED',day=day)
    return dict(status=status,day=day,funds=sorted(funds),missing_prices=[s for s,c in charts.items() if c is None],
                source_errors={f:h['error'] for f,h in holdings.items() if 'error' in h})


def tick(root, now):
    local = now.astimezone(ET)
    day = local.date().isoformat()
    if not time(8,30)<=local.time()<time(9,50) or not exchange().is_session(day):
        return None
    folder = Path(root)/'state/constituent-sizing'
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    attempt = folder/(day+'.attempt')
    if (folder/(day+'.json')).exists() or attempt.exists() and now.timestamp()-attempt.stat().st_mtime<540:
        return None
    attempt.touch()
    return prepare(root,day,partial=local.time()>=time(9,40))
