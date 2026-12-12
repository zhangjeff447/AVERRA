"""Free-first issuer data. Does not change either frozen analyst or policy."""
import calendar,copy,html,json,math,os,re,statistics
from datetime import datetime,date,timedelta,timezone
from pathlib import Path
from urllib.parse import urlencode
from common import atomic,read,sha,digest,utcnow,ROOT

QQQ_C='https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103?expand=nav&idType=cusip&variationType=fundCharacteristics&productType=ETF'
QQQ_H='https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103/holdings/fund?idType=cusip&productType=ETF'
SMH_C='https://www.vaneck.com/Main/ContentAreaUsBlock/GetContent/?blockid=231096&pageid=233107&reactlang=en&reactctr=us'
SMH_H='https://www.vaneck.com/Main/HoldingsBlock/GetContent/?blockid=144458&pageid=233107&ticker=SMH&reactlang=en&reactctr=us'
SIA='https://www.semiconductors.org/wp-json/wp/v2/posts?search=global%20semiconductor%20sales&per_page=3&orderby=date&order=desc&_fields=date_gmt,link,title,content'

def number(value):
    if isinstance(value,bool):raise ValueError('boolean_number')
    n=float(str(value).replace(',','').replace('$',''))
    if not math.isfinite(n):raise ValueError('nonfinite_number')
    return n

def text(markup):return re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',markup))).strip()

def metric(value,receipt,*,provider,as_of,methodology,underlying=None,kind='observed',units='ratio',**extra):
    at=datetime.fromisoformat(receipt['retrieved_at']);d=date.fromisoformat(as_of)
    if at.tzinfo is None or d>at.date():raise ValueError('publication_or_observation_future')
    result=dict(value=number(value),provider=provider,as_of=as_of,available_at=receipt['retrieved_at'],retrieved_at=receipt['retrieved_at'],updated_at=receipt['retrieved_at'],
                source_url=receipt['source_url'],raw_sha256=receipt['sha256'],raw_path=receipt['path'],methodology=methodology,data_kind=kind,units=units,**extra)
    if underlying:result.update(scope='fund_underlying',underlying=underlying)
    return result

class PublicCache:
    def __init__(self,state,network):self.root=Path(state)/'public-cache';self.network=network
    def fetch(self,url,*,days=1):
        folder=self.root/digest(url);folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        receipts=sorted(folder.glob('*.json'))
        if receipts:
            old=read(receipts[-1]);age=(datetime.now(timezone.utc)-datetime.fromisoformat(old['retrieved_at'])).total_seconds()
            p=Path(old['path'])
            if old['source_url']!=url or not p.resolve().is_relative_to(self.root.resolve()) or not p.exists() or sha(p)!=old['sha256'] or age<0:raise ValueError('public_cache_integrity_or_future')
            status=p.with_suffix('.validation')
            if status.exists() and read(status).get('passed') is False:days=min(days,1)
            if age<days*86400:return json.loads(p.read_text()),old
        raw=self.network.get(url);at=utcnow();stamp=at.replace(':','').replace('+','_');p=folder/(stamp+'.raw')
        p.write_text(raw);p.chmod(0o600)
        receipt=dict(source_url=url,retrieved_at=at,path=str(p.resolve()),sha256=sha(p))
        atomic(folder/(stamp+'.json'),receipt)
        return json.loads(raw),receipt

def qqq_characteristics(raw,receipt):
    if raw.get('cusip')!='46090E103' or raw.get('currencyCode')!='USD':raise ValueError('qqq_identity')
    asof=raw['effectiveDate'];out={}
    definitions={
      'forward_pe':('forwardPriceToEarningsRatio','Invesco QQQ published forward PE; estimated next12-month earnings; issuer aggregation; v1','issuer_reported_forward_estimate'),
      'pb':('priceToBookRatio','Invesco QQQ published weighted harmonic price/book; v1','issuer_reported_observation')}
    for name,(field,basis,kind) in definitions.items():
        value=raw.get(field)
        if value is None:continue
        effective=raw.get(field+'EffectiveDate') or asof
        out[name]=metric(value,receipt,provider='invesco',as_of=effective,methodology=basis,underlying='QQQ',kind=kind,
                         coverage_assurance='Issuer fund aggregate; constituent financial coverage not independently verified',horizon='next12months' if name=='forward_pe' else 'book_value')
    context=dict(reported_pe=raw.get('priceToEarningsRatio'),as_of=asof,source=receipt,
                 pe_status='HORIZON_NOT_EXPLICIT_NO_TRAILING_MAPPING',note='Never derive PEG or growth from trailing/forward PE difference')
    return out,context

def holdings(raw,receipt,symbol):
    if symbol=='QQQ':
        if raw.get('cusip')!='46090E103':raise ValueError('qqq_holdings_identity')
        rows=raw['holdings'];asof=raw['effectiveBusinessDate'];provider='invesco'
        records=[dict(symbol=x.get('ticker'),weight=None if x.get('percentageOfTotalNetAssets') is None else number(x['percentageOfTotalNetAssets'])/100,
                      security_type=x.get('securityTypeName'),identifier=x.get('cusip'),name=x.get('issuerName'),
                      equity=x.get('securityTypeName')=='Common Stock' or str(x.get('securityTypeName','')).startswith('American Depository Receipt')) for x in rows]
        if raw.get('totalNumberOfHoldings')!=len(rows):raise ValueError('qqq_holdings_truncated')
    else:
        raw=raw['data']
        if raw.get('Ticker')!='SMH' or raw.get('BlockId')!=144458 or raw.get('IsTopTen') is not False:raise ValueError('smh_holdings_identity_or_topten')
        rows=raw['Holdings'];asof=datetime.strptime(raw['AsOfDate'],'%m/%d/%Y').date().isoformat();provider='vaneck'
        if any(x.get('PortfolioTicker')!='SMH' for x in rows):raise ValueError('smh_mixed_funds')
        records=[dict(symbol=x.get('Label','').strip(),weight=number(x['Weight'])/100,security_type=x.get('AssetClass'),identifier=x.get('FIGI'),name=x.get('HoldingName'),equity=x.get('AssetClass')=='Stock') for x in rows]
    equity=[dict(symbol=r['symbol'],weight=r['weight'],metrics={}) for r in records if r['equity']]
    if not equity or any(not r['symbol'] or r['weight'] is None or r['weight']<0 for r in equity) or len({r['symbol'] for r in equity})!=len(equity):raise ValueError('holdings_equity_schema')
    # Do not normalize away cash, derivatives, liabilities, nulls or missing companies.
    snapshot=dict(underlying=symbol,as_of=asof,available_at=receipt['retrieved_at'],retrieved_at=receipt['retrieved_at'],updated_at=receipt['retrieved_at'],provider=provider,
                  source_url=receipt['source_url'],raw_path=receipt['path'],raw_sha256=receipt['sha256'],holdings=equity,
                  methodology='Issuer complete holdings response; absolute NAV weights; equity/ADR subset without renormalization; v1',
                  source_positions=records,source_position_count=len(records),equity_weight_coverage=sum(r['weight'] for r in equity),
                  signed_total_known_weight=sum(r['weight'] for r in records if r['weight'] is not None),null_weight_positions=sum(r['weight'] is None for r in records),
                  excluded_positions=[r for r in records if not r['equity']],financial_metrics_coverage=0.)
    date.fromisoformat(asof)
    return snapshot

def smh_characteristics(raw,receipt,identity):
    if raw.get('blockId')!=231096 or identity.get('underlying')!='SMH':raise ValueError('smh_characteristics_identity')
    markup=raw['markup'];plain=text(markup)
    when=re.search(r'Fundamentals\s+as of\s+(\d{2}/\d{2}/\d{4})',plain)
    if not when:raise ValueError('smh_fundamentals_date')
    asof=datetime.strptime(when[1],'%m/%d/%Y').date().isoformat();out={}
    for name,label in [('pe','Price/Earnings Ratio'),('pb','Price/Book Ratio')]:
        for li in re.findall(r'<li\b[^>]*>(.*?)</li>',markup,re.S|re.I):
            p=text(li)
            if label not in p:continue
            values=re.findall(r'(-?\d+(?:\.\d+)?)\s*$',p)
            if len(values)!=1 or 'weighted harmonic' not in p.lower():raise ValueError('smh_ratio_schema_or_method')
            if name=='pe' and 'last twelve months earnings' not in p.lower():raise ValueError('smh_pe_not_ttm')
            basis='VanEck US SMH weighted harmonic '+('trailing12-month PE' if name=='pe' else 'price/book')+'; issuer full fund aggregate; v1'
            out[name]=metric(values[0],receipt,provider='vaneck',as_of=asof,methodology=basis,underlying='SMH',kind='issuer_reported_observation',
                             horizon='trailing12months' if name=='pe' else 'book_value',coverage_assurance='Issuer fund aggregate; loss-maker handling not independently reconstructed')
    if set(out)!={'pe','pb'}:raise ValueError('smh_missing_expected_ratios')
    return out

def sia_sales(raw,receipt):
    records=[]
    for post in raw:
        published=datetime.fromisoformat(post['date_gmt']+'+00:00')
        if published>datetime.fromisoformat(receipt['retrieved_at']):continue
        body=text(post['content']['rendered'])
        monthly=re.search(r'global (?:semiconductor )?sales were \$([\d.]+) billion during the month of ([A-Za-z]+) (\d{4})',body,re.I)
        if not monthly or 'three-month moving average' not in body.lower():continue
        # Use the same monthly sentence so a quarter or regional rate cannot be picked up.
        tail=body[monthly.end():]
        yoy=re.match(r', an? (increase|decrease) of (\d+(?:\.\d+)?)% compared to ([A-Za-z]+) (\d{4})',tail,re.I)
        if yoy:
            direction,change,prior_month,prior_year=yoy.groups()
            sign=1 if direction.lower()=='increase' else -1
        else:
            yoy=re.search(r'(\d+(?:\.\d+)?)% (more|less) than the ([A-Za-z]+) (\d{4}) total',tail[:220],re.I)
            if not yoy:continue
            change,direction,prior_month,prior_year=yoy.groups()
            sign=1 if direction.lower()=='more' else -1
        if monthly[2].lower()!=prior_month.lower() or int(monthly[3])-int(prior_year)!=1:continue
        month=datetime.strptime(monthly[2],'%B').month;year=int(monthly[3])
        asof=date(year,month,calendar.monthrange(year,month)[1]).isoformat()
        if date.fromisoformat(asof)>published.date():continue
        records.append(metric(float(change)*sign,receipt,provider='sia',as_of=asof,
            methodology='SIA/WSTS actual global semiconductor sales YoY; three-month moving average, not industry profits; v1',units='percent_yoy',
            published_at=published.isoformat(),publication_url=post['link'],sales_billions_usd=number(monthly[1])))
    if not records:raise ValueError('sia_actual_monthly_sales_schema_missing')
    return max(records,key=lambda r:(r['as_of'],r['published_at']))


def nasdaq_volatility(raw,receipt,day):
    from etf.calendar import exchange,previous_session
    data=raw['data']
    if data.get('symbol')!='QQQ':raise ValueError('nasdaq_identity')
    pairs=[]
    for r in data['tradesTable']['rows']:
        d=datetime.strptime(r['date'],'%m/%d/%Y').date().isoformat()
        if d<day:
            value=number(r['close'])
            if value<=0:raise ValueError('nasdaq_nonpositive')
            pairs.append((d,value))
    pairs.sort();dates=[d for d,v in pairs]
    if len(pairs)<21 or dates!=sorted(set(dates)) or dates[-1]!=previous_session(day):raise ValueError('nasdaq_missing_prior_completed_session')
    selected=pairs[-21:];expected=[d.strftime('%Y-%m-%d') for d in exchange().sessions_in_range(selected[0][0],selected[-1][0])]
    if [d for d,v in selected]!=expected:raise ValueError('nasdaq_gapped_history')
    px=[v for d,v in selected];vol=statistics.stdev(math.log(b/a) for a,b in zip(px,px[1:]))*math.sqrt(252)
    return metric(vol,receipt,provider='nasdaq',as_of=selected[-1][0],methodology='B-only20 prior completed-session QQQ closing-price log-return annualized volatility; v1',
                  underlying='QQQ',units='annualized_fraction',history_start=selected[0][0],completed_observations=21,not_a_forecast=True)

def load_data_keys():
    """Optional new Shadow-only file. Never inspect another service's credentials."""
    p=ROOT/'config/b-data.env'
    if not p.exists():return {}
    if not p.resolve().is_relative_to(ROOT) or p.stat().st_mode&0o077 or p.stat().st_size>4096:raise ValueError('dedicated_data_key_file_permissions_or_path')
    keys={}
    for line in p.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):continue
        k,sep,v=line.partition('=');k=k.strip();v=v.strip()
        if k not in ('ETF_B_FINNHUB_API_KEY','ETF_B_FRED_API_KEY') or not sep or not re.fullmatch(r'[A-Za-z0-9_-]{10,200}',v):raise ValueError('dedicated_data_key_file_invalid')
        keys[k]=v
    os.environ.update(keys)
    return {k:True for k in keys}

def collect(state,day,network):
    from etf.dual import sources
    from etf.dual.store import locked
    state=Path(state);root=state/'B';sources.get=network.get
    load_data_keys()
    def fetch():
        # Macro priority and free-first: do not spend the optional paid-key budget
        # before the six essential FRED series. Suppression is process-local only.
        key=os.environ.pop('ETF_B_FINNHUB_API_KEY',None)
        try:base=sources.collect(root,day)
        finally:
            if key:os.environ['ETF_B_FINNHUB_API_KEY']=key
        out=copy.deepcopy(base['input']);out['cutoff']=utcnow();out.update(holdings={},semiconductor={})
        # Frozen collector timestamps its start, before the GETs. The adapter
        # conservatively admits FRED facts only after the complete local read.
        # This is an acquisition upper bound, not a new publisher release or a
        # claim that a cached raw response was refreshed over HTTP.
        for item in out.get('macro',{}).values():
            item['collector_started_at']=item.get('retrieved_at')
            item['available_at']=item['retrieved_at']=item['updated_at']=out['cutoff']
            item['timestamp_semantics']='Conservative local acquisition after raw collection/cache read; not publisher release time or proof of a new HTTP refresh'
        health=[x for x in base['health'] if 'FINNHUB_KEY_MISSING' not in x];context={};artifacts={};cache=PublicCache(root,network)
        if not key:health.append('OPTIONAL_DEDICATED_FINNHUB_KEY_MISSING_FREE_SOURCES_ENABLED')
        def obtain(name,url,parser,ttl=1):
            receipt=None
            try:
                raw,receipt=cache.fetch(url,days=ttl);artifacts[name]=receipt
                value=parser(raw,receipt)
                atomic(Path(receipt['path']).with_suffix('.validation'),dict(at=utcnow(),passed=True))
                return value
            except Exception as e:
                if receipt:atomic(Path(receipt['path']).with_suffix('.validation'),dict(at=utcnow(),passed=False,error_type=type(e).__name__))
                health.append(name+':'+type(e).__name__);return None
        q=obtain('QQQ_CHARACTERISTICS',QQQ_C,qqq_characteristics,7)
        if q:out['valuations']['QQQ'].update(q[0]);context['QQQ']=q[1]
        for s,url in [('SMH',SMH_H),('QQQ',QQQ_H)]:
            h=obtain(s+'_HOLDINGS',url,lambda raw,receipt,s=s:holdings(raw,receipt,s))
            if h:out['holdings'][s]=h
        if 'SMH' in out['holdings']:
            vals=obtain('SMH_CHARACTERISTICS',SMH_C,lambda raw,receipt:smh_characteristics(raw,receipt,out['holdings']['SMH']),7)
            if vals:out['valuations']['SMH'].update(vals)
        sector=obtain('SIA_SALES',SIA,sia_sales,1)
        if sector:out['semiconductor']['sales_yoy']=sector
        begin=(date.fromisoformat(day)-timedelta(days=70)).replace(day=1).isoformat()
        url='https://api.nasdaq.com/api/quote/QQQ/historical?'+urlencode(dict(assetclass='etf',fromdate=begin,todate=day,limit=70))
        vol=obtain('NASDAQ_QQQ_RISK',url,lambda raw,receipt:nasdaq_volatility(raw,receipt,day))
        if vol:out['leverage']=dict(qqq_volatility=vol)
        # A key is never assumed to provide fund aggregates or forecast rights.
        # One optional fallback is affordable; raw responses remain quarantined.
        if key and 'SMH' not in out['holdings']:
            try:
                raw=network.get('https://finnhub.io/api/v1/etf/holdings?symbol=SMH',{'X-Finnhub-Token':key})
                p=root/'raw'/(day+'-optional-finnhub-SMH.json');p.write_text(raw);p.chmod(0o600)
                health.append('FINNHUB_RAW_HOLDINGS_QUARANTINED_NOT_SCORED')
            except Exception as e:health.append('OPTIONAL_FINNHUB:'+type(e).__name__)
        out['cutoff']=utcnow()
        # Preserve comparable observed issuer PE snapshots; never backdate new
        # downloads or turn repeated daily views of one month into 36 samples.
        for symbol,values in out['valuations'].items():
            if 'pe' in values:
                item=values['pe'];locked(root/'valuation-observations.sqlite',symbol+':'+item['as_of']+':'+digest(item),item,lambda:item)
                import sqlite3
                with sqlite3.connect(root/'valuation-observations.sqlite') as db:
                    old=[json.loads(p) for p,h in db.execute('SELECT payload,output_hash FROM results') if digest(json.loads(p))==h]
                values['pe_history']=[r for r in old if r.get('underlying')==symbol and r.get('methodology')==item['methodology'] and r['as_of']<item['as_of'] and r['available_at']<=out['cutoff']]
        history=dict(status='CURRENT_VINTAGE_ONLY_NOT_HISTORICAL_AS_KNOWN',available_at=out['cutoff'],
                     source='six archived FRED current-vintage CSVs; older observation dates do not imply past availability',
                     alfred_api_key_present=bool(os.environ.get('ETF_B_FRED_API_KEY')),historical_replay_authorized=False)
        return dict(input=out,health=health,artifacts=artifacts,context=context,macro_history=history,retrieval_mode='V3_1_FREE_ISSUER_FRED_NASDAQ_SIA',
                    validation_scope='Issuer published metrics are observations of reports; forward PE is a forecast estimate, not realized earnings')
    return locked(root/'enriched-source-cache.sqlite',day+':v3.2-receipts-v1',dict(day=day,collector='v3.2-receipts-v1'),fetch)
