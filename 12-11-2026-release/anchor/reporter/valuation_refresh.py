"""After-close refresh for the public-data ETF valuation snapshot."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import fcntl
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.parse import urlencode
import xml.etree.ElementTree as ElementTree
import zipfile
import io
from zoneinfo import ZoneInfo

import requests

from etf.calendar import exchange, previous_session
from valuation_model import MANUAL, OPTIONAL, SYMBOLS, close_prices, compute, holdings, spy_holdings, us_metrics

NY = ZoneInfo('America/New_York')
QQQ_HOLDINGS = ('https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/'
                '46090E103/holdings/fund?idType=cusip&productType=ETF')
SMH_HOLDINGS = ('https://www.vaneck.com/Main/HoldingsBlock/GetContent/?blockid=144458'
                '&pageid=233107&ticker=SMH&reactlang=en&reactctr=us')
# S&P 500 weights for VOO: SPY's daily holdings workbook (State Street), same index as VOO.
SPY_HOLDINGS = 'https://www.ssga.com/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx'
SEC_TICKERS = 'https://www.sec.gov/files/company_tickers.json'
SEC_FACTS = 'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json'
NASDAQ = ('https://api.nasdaq.com/api/quote/{symbol}/historical?assetclass=etf'
          '&fromdate={start}&todate={end}&limit=5')
CLIENT = {'User-Agent':'Averra valuation research public-data client',
          'Accept':'application/json, text/plain, */*'}
# SEC fair-access policy: the User-Agent must name the requester and a contact address; the old one
# without an address has been refused (HTTP 403) since 2026-11-13. Same identity as constituent_sizing.
SEC_HEADERS = {'User-Agent':'Averra ETF public research research@averra.ai'}
NASDAQ_HEADERS = {
    'User-Agent':'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
    'Accept':'application/json', 'Referer':'https://www.nasdaq.com/',
}


def atomic_bytes(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            stream_path = Path(stream.name)
            stream_path.chmod(0o644)
            stream_path.replace(path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def atomic_json(path, data):
    atomic_bytes(path,(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode())


def read_json(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data,dict) else {}
    except (OSError, ValueError):
        return {}


def get(url, *, headers=None):
    try:
        response = requests.get(url,headers=headers or CLIENT,timeout=(6,12),allow_redirects=False)
    except requests.RequestException as exc:
        raise ValueError(f'{type(exc).__name__}:{url.split("/")[2]}') from None
    if response.status_code!=200:
        raise ValueError(f'HTTP_{response.status_code}:{url.split("/")[2]}')
    return response.content


def due_session(now):
    if now.tzinfo is None:
        raise ValueError('aware_clock_required')
    local = now.astimezone(NY)
    day = local.date()
    cal = exchange()
    if not cal.is_session(day.isoformat()):
        return None
    close = cal.session_close(day.isoformat()).to_pydatetime()
    if local >= close + timedelta(minutes=90) and local.hour < 23:
        return day
    return None


def xlsx_rows(raw):
    """First worksheet of an .xlsx as rows of cell strings (standard library only)."""
    book = zipfile.ZipFile(io.BytesIO(raw))
    m = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    shared = []
    if 'xl/sharedStrings.xml' in book.namelist():
        for item in ElementTree.fromstring(book.read('xl/sharedStrings.xml')).iter(m+'si'):
            shared.append(''.join(t.text or '' for t in item.iter(m+'t')))
    rows = []
    for row in ElementTree.fromstring(book.read('xl/worksheets/sheet1.xml')).iter(m+'row'):
        cells = []
        for cell in row.iter(m+'c'):
            value = cell.find(m+'v')
            if value is None:
                cells.append(''.join(t.text or '' for t in cell.iter(m+'t')))
            else:
                cells.append(shared[int(value.text)] if cell.get('t') == 's' else value.text or '')
        rows.append(cells)
    return rows


def sec_metrics(ciks, names, as_of, fetch, *, deadline, required=None):
    """`required`: how many leading CIKs must be read; past the deadline the rest are skipped."""
    source, failures, receipts = {}, [], {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for start in range(0,len(ciks),4):
            if time.monotonic() >= deadline:
                if required is not None and start >= required:
                    failures.extend((cik,'time_budget_skipped') for cik in ciks[start:])
                    break
                raise ValueError('sec_refresh_time_budget')
            batch = ciks[start:start+4]
            began = time.monotonic()
            network = False
            for cik, output, receipt, error in pool.map(fetch,batch):
                network = network or not (receipt or {}).get('cached')
                if output is None:
                    failures.append((cik,error))
                    continue
                receipts[str(cik)] = receipt
                for symbol in names[cik]:
                    try:
                        source[symbol] = us_metrics(output,symbol,as_of)
                    except (ArithmeticError,KeyError,TypeError,ValueError):
                        failures.append((cik,'financial_fields_invalid'))
            if start==0 and len(failures)==len(batch) and not source:
                raise ValueError('sec_companyfacts_unavailable')
            if start+4<len(ciks) and network:          # SEC pacing; cache reads need none
                time.sleep(max(0,1.1-(time.monotonic()-began)))
    return source,failures,receipts


def refresh(root, market_day, *, getter=get, clock=lambda:datetime.now(timezone.utc)):
    work = root/'state/valuation'
    receipts = {}

    def read_source(name,url,headers=None):
        raw = getter(url,headers=headers)
        data = json.loads(raw)
        receipts[name] = {'url':url,'sha256':hashlib.sha256(raw).hexdigest(),
                          'received_at':clock().isoformat()}
        return data

    qqq = read_source('QQQ holdings',QQQ_HOLDINGS)
    smh = read_source('SMH holdings',SMH_HOLDINGS)
    as_of, groups = holdings(qqq,smh)
    if as_of not in (market_day,date.fromisoformat(previous_session(market_day.isoformat()))):
        raise ValueError('holdings_dates_stale_or_future')
    gaps = {}
    try:
        raw = getter(SPY_HOLDINGS,headers=NASDAQ_HEADERS|{'Accept':'*/*','Referer':'https://www.ssga.com/'})
        receipts['SPY holdings'] = {'url':SPY_HOLDINGS,'sha256':hashlib.sha256(raw).hexdigest(),
                                    'received_at':clock().isoformat()}
        spy = xlsx_rows(raw)
        groups['VOO'] = spy_holdings(spy,groups['QQQ'],as_of)
    except (ValueError, KeyError, TypeError, IndexError, OSError, StopIteration,
            zipfile.BadZipFile, ElementTree.ParseError) as exc:
        spy, gaps['VOO'] = None, (str(exc) if isinstance(exc,ValueError) else type(exc).__name__)[:80]
    closes = {}
    for symbol in SYMBOLS:
        if symbol not in groups:
            continue
        try:
            closes[symbol] = close_prices(read_source(symbol+' close',NASDAQ.format(
                symbol=symbol,start=as_of,end=market_day),NASDAQ_HEADERS),symbol,{as_of,market_day})
        except (ValueError, KeyError, TypeError, OSError):
            url = 'https://query1.finance.yahoo.com/v8/finance/chart/'+symbol+'?'+urlencode(
                dict(range='1mo',interval='1d'))
            try:
                raw = read_source(symbol+' close',url)
                closes[symbol] = yahoo_completed_closes(raw,symbol,{as_of,market_day},clock())
            except (ValueError, KeyError, TypeError, OSError):
                if symbol not in OPTIONAL:
                    raise
                del groups[symbol]
                gaps[symbol] = 'close_unavailable'
    core = sorted({name for key in ('QQQ','SMH') for name,_,_ in groups[key]}-MANUAL.keys())
    symbols = sorted({name for group in groups.values() for name,_,_ in group}-MANUAL.keys())
    index_path = work/'company-index.json'
    cached = read_json(index_path)
    try:
        prior = datetime.fromisoformat(cached['receipt']['received_at'])
        if not timedelta(0)<=clock()-prior<=timedelta(days=7):
            raise ValueError('sec_index_stale')
        mapping = cached['data']
        receipts['SEC company index'] = cached['receipt']
    except (KeyError, TypeError, ValueError):
        mapping = read_source('SEC company index',SEC_TICKERS,SEC_HEADERS)
        atomic_json(index_path,{'data':mapping,'receipt':receipts['SEC company index']})
    index = {row['ticker']:row['cik_str'] for row in mapping.values()}
    names = {}
    for symbol in symbols:
        if symbol in index:
            names.setdefault(index[symbol],[]).append(symbol)
    if not names:
        raise ValueError('sec_company_index_empty')
    # QQQ / SMH companies are read first and refreshed daily; the other S&P 500 companies (VOO only)
    # are refreshed every 5-7 days, spread by CIK, and are skipped when the time budget runs out.
    core_ciks = sorted({index[s] for s in core if s in index})
    order = core_ciks+sorted(set(names)-set(core_ciks))

    def max_age(cik):
        return timedelta(hours=18) if cik in core_ciks else timedelta(days=5,hours=cik%48)

    def load_company(cik):
        cache = work/'cache'/f'{cik}.json.gz'
        try:
            url = SEC_FACTS.format(cik=cik)
            now = clock()
            if cache.exists():
                try:
                    item = json.loads(gzip.decompress(cache.read_bytes()))
                    stamp = datetime.fromisoformat(item['receipt']['received_at'])
                    if item['cik']==cik and timedelta(0)<=now-stamp<=max_age(cik):
                        return cik,item['tags'],dict(item['receipt'],cached=True),None
                except (OSError, KeyError, ValueError, TypeError):
                    pass
            raw = getter(url,headers=SEC_HEADERS)
            payload = json.loads(raw)
            # data.sec.gov gives some (newer) companies' cik as a string.
            if int(payload['cik'])!=cik:
                raise ValueError('sec_company_identity')
            tags = payload['facts'].get('us-gaap',{})
            receipt = {'url':url,'sha256':hashlib.sha256(raw).hexdigest(),'received_at':clock().isoformat()}
            item = {'cik':cik,'tags':tags,'receipt':receipt}
            atomic_bytes(cache,gzip.compress(json.dumps(item).encode(),compresslevel=1))
            return cik,tags,receipt,None
        except (OSError,ValueError,KeyError,TypeError) as exc:
            return cik,None,None,str(exc)[:100] if isinstance(exc,ValueError) else type(exc).__name__

    facts,failures,sec_receipts=sec_metrics(order,names,as_of,load_company,deadline=time.monotonic()+175,
                                            required=len(core_ciks))
    snapshot,audit=compute(groups,facts,closes,as_of,market_day,observed_day=market_day)
    for symbol,reason in gaps.items():
        snapshot.setdefault('unavailable',{})[symbol]=reason
    snapshot['price_source'] = ' · '.join(s+' '+('Yahoo Finance' if 'finance.yahoo.com' in
        receipts[s+' close']['url'] else 'Nasdaq')+' completed close' for s in SYMBOLS if s in snapshot['symbols'])
    published = clock()
    snapshot['available_at']=published.isoformat()
    archive = work/'results'/f"{market_day}-{published:%H%M%S%f}.json"
    atomic_json(archive,{'snapshot':snapshot,'source_receipts':receipts,'sec_receipts':sec_receipts,
                         'sec_failures':failures,'holdings':{'QQQ':qqq,'SMH':smh,'SPY':spy},'constituents':audit})
    atomic_json(root/'data/valuation-telegram.json',snapshot)
    return snapshot


def yahoo_completed_closes(payload,symbol,days,now):
    chart = payload['chart']['result'][0]
    meta = chart['meta']
    session_close = exchange().session_close(max(days).isoformat()).to_pydatetime()
    if (meta['symbol']!=symbol or meta['currency']!='USD' or meta.get('instrumentType')!='ETF'
            or meta.get('regularMarketTime',0)<session_close.timestamp()-120 or now<session_close):
        raise ValueError('yahoo_close_identity_or_finality')
    closes = {}
    quote = chart['indicators']['quote'][0]
    for i, stamp in enumerate(chart['timestamp']):
        day = datetime.fromtimestamp(stamp,NY).date()
        if day not in days:
            continue
        c,h,l,v = (quote[k][i] for k in ('close','high','low','volume'))
        if day in closes or not 0<l<=c<=h or v<=0:
            raise ValueError('yahoo_close_invalid')
        closes[day] = c
    if closes.keys()!=days:
        raise ValueError('missing_completed_close')
    return closes


def tick(root, now, *, update=refresh):
    day = due_session(now)
    if day is None:
        return None
    work = root/'state/valuation'
    work.mkdir(parents=True,exist_ok=True)
    with (work/'refresh.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return {'status':'VALUATION_BUSY'}
        day_key = day.isoformat()
        published = read_json(root/'data/valuation-telegram.json')
        if published.get('market_as_of')==day_key and published.get('model')=='DCF_FCF_V1':
            return {'status':'VALUATION_ALREADY_PUBLISHED','date':day_key}
        attempts = work/'attempt.json'
        state = read_json(attempts)
        count = state.get('count',0) if state.get('date')==day_key else 0
        if count>=3 or (count and (now-datetime.fromisoformat(state['at']))<timedelta(minutes=30)):
            return {'status':'VALUATION_RETRY_DEFERRED','date':day_key}
        attempt = {'date':day_key,'at':now.isoformat(),'count':count+1,'status':'RUNNING'}
        atomic_json(attempts,attempt)
        try:
            update(root,day)
            result = {'status':'VALUATION_PUBLISHED','date':day_key}
        except Exception as exc:
            reason = str(exc)[:160] if isinstance(exc,ValueError) else type(exc).__name__
            result = {'status':'VALUATION_DEFERRED','date':day_key,'reason':reason}
        atomic_json(attempts,{**attempt,**result})
        return result
