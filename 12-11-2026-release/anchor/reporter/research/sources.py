"""Budgeted public evidence retrieval; models select IDs, never arbitrary URLs."""
import csv
from contextlib import closing
from datetime import date,datetime,timedelta,timezone
import hashlib
import html
import io
import json
from pathlib import Path
import re
from urllib.parse import urlencode,urlparse
from urllib.request import Request,build_opener,HTTPRedirectHandler
from ledger import seal


def catalog(day):
    begin=(date.fromisoformat(day)-timedelta(days=550)).isoformat()
    sources={
        'QQQ_ISSUER':dict(url='https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103?expand=nav&idType=cusip&variationType=fundCharacteristics&productType=ETF',origin_id='issuer:invesco:QQQ',scope=['QQQ','TQQQ'],kind='issuer_valuation'),
        'SMH_ISSUER':dict(url='https://www.vaneck.com/Main/ContentAreaUsBlock/GetContent/?blockid=231096&pageid=233107&reactlang=en&reactctr=us',origin_id='issuer:vaneck:SMH',scope=['SMH'],kind='issuer_valuation'),
        'SEMICONDUCTOR_SALES':dict(url='https://www.semiconductors.org/wp-json/wp/v2/posts?search=global%20semiconductor%20sales&per_page=3&orderby=date&order=desc&_fields=date_gmt,link,title,content',origin_id='industry:SIA-WSTS',scope=['SMH'],kind='industry_sales')}
    for symbol in ('QQQ','SMH','TQQQ'):
        sources[symbol+'_INDEPENDENT_PRICES']=dict(url='https://api.nasdaq.com/api/quote/'+symbol+'/historical?'+urlencode(dict(assetclass='etf',fromdate=begin,todate=day,limit=400)),origin_id='market-price:'+symbol,scope=[symbol],kind='independent_price_history')
    for series in ('DFF','DGS10','DGS2','CPIAUCSL','NFCI'):
        sources['FRED_'+series]=dict(url='https://fred.stlouisfed.org/graph/fredgraph.csv?'+urlencode(dict(id=series,cosd=begin,coed=day)),origin_id='macro:FRED:'+series,scope=['QQQ','SMH','TQQQ'],kind='macro_observations')
    return sources


def visible_text(raw):
    try:return json.dumps(json.loads(raw),ensure_ascii=False,separators=(',',':'))[:3500]
    except ValueError:
        return html.unescape(re.sub('<[^>]+>',' ',re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',raw,flags=re.S|re.I)))[:3500]


class EvidenceClient:
    def __init__(self,day,destination,*,max_requests=6,timeout=6,fetch=None,expected_session=None):
        self.day=day;self.destination=Path(destination);self.destination.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.catalog=catalog(day);self.max_requests=max_requests;self.timeout=timeout;self.fetch=fetch or self._get
        self.requests=0;self.seen=set();self.content_seen=set();self.failures=[];self.expected_session=expected_session
    def _get(self,url):
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):raise PermissionError('evidence_redirect_denied')
        request=Request(url,headers={'User-Agent':'ETF-Duo-ReadOnly-Research/2','Accept':'application/json,text/csv,text/html'},method='GET')
        with build_opener(NoRedirect()).open(request,timeout=self.timeout) as response:
            body=response.read(750001)
            if len(body)>750000:raise ValueError('evidence_too_large')
            return body.decode('utf-8')
    def retrieve(self,source_id,*,claim_id,requested_by,deadline):
        if source_id not in self.catalog:raise ValueError('unapproved_evidence_source')
        if source_id in self.seen:return None
        if datetime.now(timezone.utc).timestamp()>=deadline:raise TimeoutError('debate_wall_budget')
        if self.requests>=self.max_requests:raise RuntimeError('evidence_request_budget')
        source=self.catalog[source_id]
        self.seen.add(source_id);self.requests+=1
        try:
            raw=self.fetch(source['url']);sha=hashlib.sha256(raw.encode()).hexdigest()
            if sha in self.content_seen:return None
            self.content_seen.add(sha)
            raw_path=self.destination/(source_id+'.raw')
            with raw_path.open('x') as handle:handle.write(raw)
            raw_path.chmod(0o600)
            record=dict(id='retrieved:'+source_id,source_id=source_id,source_url=source['url'],
                origin_id=source['origin_id'],raw_sha256=sha,scope=source['scope'],kind=source['kind'],
                retrieved_at=datetime.now(timezone.utc).isoformat(),as_of='REQUIRES_CONTENT_VERIFICATION',
                claim_id=claim_id,requested_by=requested_by,excerpt=visible_text(raw),
                origin_assurance='Publisher host identified; shared upstream and economic basis still require review.',
                untrusted_source_content=True)
            record.update(parse_facts(source_id,raw,self.expected_session))
            seal(self.destination/(source_id+'.json'),record)
            return record
        except Exception as error:
            self.failures.append(dict(source_id=source_id,claim_id=claim_id,error_type=type(error).__name__))
            return None


def parse_facts(source_id,raw,expected_session=None):
    out=dict(as_of='UNVERIFIED',facts={})
    try:
        if source_id.endswith('_INDEPENDENT_PRICES'):
            value=json.loads(raw)['data'];symbol=source_id.split('_')[0]
            if value['symbol']!=symbol:raise ValueError('ticker_identity')
            rows=[]
            for row in value['tradesTable']['rows']:
                day=datetime.strptime(row['date'],'%m/%d/%Y').date().isoformat()
                price=float(row['close'].replace('$','').replace(',',''))
                if price>0 and (not expected_session or day<=expected_session):rows.append((day,price))
            rows.sort()
            if not rows or expected_session and rows[-1][0]!=expected_session:raise ValueError('reference_session_missing')
            out.update(as_of=rows[-1][0],facts=dict(symbol=symbol,close_usd=rows[-1][1],rows=len(rows),basis='Nasdaq published raw closing price; not normalized total-return SMA'))
        elif source_id=='QQQ_ISSUER':
            value=json.loads(raw)
            if value.get('cusip')!='46090E103':raise ValueError('issuer_identity')
            day=date.fromisoformat(value['effectiveDate']).isoformat()
            out.update(as_of=day,facts={k:value.get(k) for k in ('priceToEarningsRatio','forwardPriceToEarningsRatio','priceToBookRatio')})
        elif source_id=='SMH_ISSUER':
            plain=html.unescape(re.sub('<[^>]+>',' ',json.loads(raw)['markup']))
            found=re.search(r'Fundamentals\s+as of\s+(\d{2}/\d{2}/\d{4})',plain)
            if found:out['as_of']=datetime.strptime(found[1],'%m/%d/%Y').date().isoformat()
        elif source_id.startswith('FRED_'):
            series=source_id[5:];rows=[r for r in csv.DictReader(io.StringIO(raw)) if r.get(series) not in (None,'','.','nan')]
            row=rows[-1];day=next(v for k,v in row.items() if k!=series)
            out.update(as_of=date.fromisoformat(day).isoformat(),facts=dict(series=series,value=float(row[series]),vintage='Current retrieval; not historical-as-known'))
        if out['as_of']!='UNVERIFIED' and out['as_of']>datetime.now(timezone.utc).date().isoformat():raise ValueError('future_observation')
    except (KeyError,ValueError,TypeError,IndexError):return dict(as_of='UNVERIFIED',facts={})
    return out


class CachedEvidenceClient(EvidenceClient):
    """Shared daily retrieval cap and cache; counts against the existing 32 GETs."""
    def __init__(self,day,destination,cache_root,network_db,**kwargs):
        import sqlite3
        self.cache=Path(cache_root)/day;self.cache.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.network_db=Path(network_db)
        super().__init__(day,destination,**kwargs)
    def retrieve(self,source_id,*,claim_id,requested_by,deadline):
        import sqlite3
        from ledger import read_seal
        if source_id not in self.catalog:raise ValueError('unapproved_evidence_source')
        if source_id in self.seen:return None
        cached=self.cache/(source_id+'.json')
        if cached.exists():
            record=read_seal(cached)['payload'];raw=self.cache/(source_id+'.raw')
            if hashlib.sha256(raw.read_bytes()).hexdigest()!=record['raw_sha256']:raise ValueError('cached_evidence_tampered')
            self.seen.add(source_id)
            if record['raw_sha256'] in self.content_seen:return None
            self.content_seen.add(record['raw_sha256'])
            record=dict(record,cache_reused=True,claim_id=claim_id,requested_by=requested_by)
            seal(self.destination/(source_id+'.json'),record)
            return record
        claim=self.cache/(source_id+'.claim')
        try:
            import os
            fd=os.open(claim,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
        except FileExistsError:
            self.seen.add(source_id);return None
        with closing(sqlite3.connect(self.network_db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            total=db.execute('SELECT COALESCE(sum(n),0) FROM network WHERE day=?',(self.day,)).fetchone()[0]
            own=db.execute("SELECT COALESCE(sum(n),0) FROM network WHERE day=? AND provider='debate'",(self.day,)).fetchone()[0]
            if total>=32 or own>=6:
                self.seen.add(source_id);raise RuntimeError('shared_daily_evidence_budget')
            db.execute("INSERT INTO network VALUES(?,'debate',1) ON CONFLICT(day,provider) DO UPDATE SET n=n+1",(self.day,))
        record=super().retrieve(source_id,claim_id=claim_id,requested_by=requested_by,deadline=deadline)
        if record:
            raw=self.destination/(source_id+'.raw')
            with (self.cache/(source_id+'.raw')).open('xb') as handle:handle.write(raw.read_bytes())
            (self.cache/(source_id+'.raw')).chmod(0o600)
            seal(cached,record)
        return record
