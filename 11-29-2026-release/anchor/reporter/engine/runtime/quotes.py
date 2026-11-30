"""Authenticated public-market-data only; no account/order endpoints."""
import json,math,os,stat
from pathlib import Path
from datetime import datetime,timezone
from urllib.parse import urlencode
from common import ROOT,atomic,sha
SYMBOLS=('SMH','QQQ','TQQQ')
BASE='https://data.alpaca.markets/v2/stocks/'

def instant(value):
    t=datetime.fromisoformat(value.replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('quote_naive_timestamp')
    return t

def keys():
    p=ROOT/'config/market-data.env'
    if not p.exists():raise ValueError('DEDICATED_MARKET_DATA_KEY_MISSING')
    if not p.is_file() or not p.resolve().is_relative_to(ROOT/'config') or p.stat().st_mode&0o077 or p.stat().st_size>4096:raise ValueError('market_data_key_file_not_private')
    out={}
    for line in p.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):continue
        k,sep,v=line.partition('=')
        if not sep or k not in ('ETF_V32_ALPACA_KEY_ID','ETF_V32_ALPACA_SECRET_KEY') or not v.strip() or any(c.isspace() for c in v.strip()):raise ValueError('market_data_key_file_invalid')
        out[k]=v.strip()
    if len(out)!=2:raise ValueError('market_data_key_pair_incomplete')
    return {'APCA-API-KEY-ID':out['ETF_V32_ALPACA_KEY_ID'],'APCA-API-SECRET-KEY':out['ETF_V32_ALPACA_SECRET_KEY']}

def _fetch(network,folder,kind,*,sealed_at,feed,credential_loader=None,timeout=None,clock=None):
    if feed!='iex':raise ValueError('feed_protocol_changed')
    headers=(credential_loader or keys)();folder=Path(folder);folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    now=clock or (lambda:datetime.now(timezone.utc))
    url=BASE+kind+'/latest?'+urlencode(dict(symbols=','.join(SYMBOLS),feed=feed,currency='USD'))
    start=now().isoformat()
    if instant(start)<instant(sealed_at):raise ValueError('request_precedes_seal')
    try:raw=network.get(url,headers,timeout=timeout) if timeout is not None else network.get(url,headers)
    finally:headers.clear()
    received=now().isoformat();p=folder/(kind+'.raw')
    with p.open('x') as out:out.write(raw)
    p.chmod(0o400)
    receipt=dict(url=url,request_started_at=start,received_at=received,raw_path=str(p.resolve()),raw_sha256=sha(p))
    atomic(folder/(kind+'-receipt.json'),receipt)
    (folder/(kind+'-receipt.json')).chmod(0o400)
    data=json.loads(raw)
    if not isinstance(data,dict) or not isinstance(data.get(kind),dict):raise ValueError('market_response_shape')
    return data,receipt

def get_package(network,folder,*,sealed_at,feed='iex'):
    result={'provider':'alpaca','feed':feed,'currency':'USD','requests':{}}
    for kind in ('quotes','trades'):
        result[kind],result['requests'][kind]=_fetch(network,folder,kind,sealed_at=sealed_at,feed=feed)
    return result


def validate(package,*,sealed_at,now,protocol,raw_root,require_evidence=True):
    from etf.calendar import exchange,is_session,ET
    seal=instant(sealed_at);now=instant(now) if isinstance(now,str) else now
    if now.tzinfo is None:raise ValueError('quote_now_naive')
    day=now.astimezone(ET).date().isoformat()
    if not is_session(day) or not exchange().session_open(day).to_pydatetime()<=now<exchange().session_close(day).to_pydatetime():raise ValueError('quote_outside_regular_session')
    if package.get('provider')!='alpaca' or package.get('feed')!=protocol['quote_feed'] or package.get('currency')!='USD':raise ValueError('quote_source_feed_currency_unverified')
    out={}
    for kind in ('quotes','trades'):
        receipt=package['requests'][kind];start=instant(receipt['request_started_at']);received=instant(receipt['received_at'])
        from urllib.parse import urlparse,parse_qs
        url=urlparse(receipt['url']);query=parse_qs(url.query)
        if url.scheme!='https' or url.netloc!='data.alpaca.markets' or url.path!='/v2/stocks/'+kind+'/latest' or query.get('feed')!=[protocol['quote_feed']] or query.get('currency')!=['USD'] or set(query.get('symbols',[''])[0].split(','))!=set(SYMBOLS):raise ValueError('quote_request_identity')
        if not seal<=start<=received<=now:raise ValueError('quote_receipt_temporal_order')
        if (now-received).total_seconds()>protocol['quote_max_age_seconds']:raise ValueError('quote_receipt_stale')
        if require_evidence:
            p=Path(receipt['raw_path'])
            if not p.resolve().is_relative_to(Path(raw_root).resolve()) or sha(p)!=receipt['raw_sha256'] or json.loads(p.read_text())!=package[kind]:raise ValueError('quote_raw_evidence_mismatch')
        data=package[kind].get(kind,{})
        if set(data)!=set(SYMBOLS):raise ValueError('quote_instrument_set')
        for symbol,item in data.items():
            t=instant(item['t']);age=(received-t).total_seconds()
            if t<seal or age<0 or age>protocol['quote_max_age_seconds'] or (now-t).total_seconds()>protocol['quote_max_age_seconds']:raise ValueError('quote_event_preseal_future_or_delayed')
            expected=('bp','ap','bs','as') if kind=='quotes' else ('p','s')
            if any(isinstance(item[k],bool) or not math.isfinite(float(item[k])) or float(item[k])<=0 for k in expected):raise ValueError('quote_price_or_size_invalid')
            if kind=='quotes' and float(item['bp'])>float(item['ap']):raise ValueError('quote_crossed_market')
            row=out.setdefault(symbol,{})
            row.update({kind+'_at':t.isoformat(),kind+'_received_at':received.isoformat(),kind+'_latency_seconds':age})
            if kind=='quotes':row.update(bid=float(item['bp']),ask=float(item['ap']))
            else:row['last']=float(item['p'])
    for row in out.values():
        if abs((instant(row['quotes_at'])-instant(row['trades_at'])).total_seconds())>protocol['quote_trade_skew_seconds']:raise ValueError('quote_trade_clock_skew')
    return dict(provider='alpaca',feed=protocol['quote_feed'],currency='USD',sealed_at=sealed_at,validated_at=now.isoformat(),symbols=out,execution_assumption='observed single-venue bid/ask plus adverse slippage; no order-book fill guarantee')
