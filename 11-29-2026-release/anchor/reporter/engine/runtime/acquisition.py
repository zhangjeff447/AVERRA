"""Bounded IEX trade-first acquisition. Never receives or changes decisions."""
import json,math,time,urllib.error
from pathlib import Path
from datetime import datetime,timezone,timedelta
import quotes


def acquire(network,folder,*,sealed_at,window_end,protocol,credential_loader=None,
            clock=None,monotonic=None,sleeper=None):
    clock=clock or (lambda:datetime.now(timezone.utc))
    monotonic=monotonic or time.monotonic;sleeper=sleeper or time.sleep
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=False,mode=0o700)
    cfg=protocol['quote_acquisition'];started=monotonic();started_at=clock()
    seal=quotes.instant(sealed_at);end=min(quotes.instant(window_end),started_at+timedelta(seconds=cfg['max_wait_seconds']))
    result=dict(status='FAIL',reason='no_complete_qualified_package',sealed_at=sealed_at,
                started_at=started_at.isoformat(),requests=[],per_symbol={s:dict(trade_first_eligible_wait_seconds=None,qualified_wait_seconds=None,pair_checks=0,pair_rejections=0) for s in quotes.SYMBOLS})
    cached={};poll=0;counts=0;kind='trades'
    def remaining():return min((end-clock()).total_seconds(),cfg['max_wait_seconds']-(monotonic()-started))
    def metrics():
        rows={};now=clock()
        for s in quotes.SYMBOLS:
            row={}
            for name,(payload,receipt) in cached.items():
                item=payload.get(name,{}).get(s,{})
                if not isinstance(item,dict):item={}
                t=item.get('t');entry=dict(event_at=t,received_at=receipt['received_at'],valid=False)
                try:
                    if not isinstance(t,str):raise ValueError('invalid_event_time')
                    event=quotes.instant(t);received=quotes.instant(receipt['received_at'])
                    fields=('p','s') if name=='trades' else ('bp','ap','bs','as')
                    finite=all(not isinstance(item[k],bool) and math.isfinite(float(item[k])) and float(item[k])>0 for k in fields)
                    age=(now-event).total_seconds()
                    entry.update(event_to_receipt_seconds=(received-event).total_seconds(),event_age_seconds=age,event_after_seal=event>=seal,
                                 valid=seal<=event<=received<=now and age<=protocol['quote_max_age_seconds'] and finite and (name!='quotes' or item['bp']<=item['ap']))
                except (KeyError,TypeError,ValueError):pass
                row[name]=entry
            if 'trades' in row and row['trades']['valid'] and result['per_symbol'][s]['trade_first_eligible_wait_seconds'] is None:
                result['per_symbol'][s]['trade_first_eligible_wait_seconds']=round(monotonic()-started,6)
            if all(n in row and row[n]['valid'] for n in ('trades','quotes')):
                skew=abs((quotes.instant(row['trades']['event_at'])-quotes.instant(row['quotes']['event_at'])).total_seconds())
                row['quote_trade_skew_seconds']=skew
                if remaining()>0 and skew<=protocol['quote_trade_skew_seconds'] and result['per_symbol'][s]['qualified_wait_seconds'] is None:
                    result['per_symbol'][s]['qualified_wait_seconds']=round(monotonic()-started,6)
            rows[s]=row
        return rows
    try:
        if started_at<seal:raise ValueError('acquisition_before_seal')
        while counts<cfg['max_requests_per_window']:
            if kind=='trades':
                if counts+2>cfg['max_requests_per_window'] or poll>=len(cfg['trade_probe_offsets_seconds']):
                    result['reason']='request_budget_reserved_for_complete_pair';break
                target=cfg['trade_probe_offsets_seconds'][poll];poll+=1
                delay=max(0,target-(monotonic()-started))
                if delay>=remaining():result['reason']='bounded_wait_timeout';break
                if delay:sleeper(delay)
                cached.clear()
            if remaining()<=0:result['reason']='bounded_wait_timeout';break
            counts+=1;row=dict(number=counts,kind=kind,request_started_at=clock().isoformat(),wait_seconds=round(monotonic()-started,6))
            result['requests'].append(row)
            try:
                payload,receipt=quotes._fetch(network,folder/str(counts),kind,sealed_at=sealed_at,feed=protocol['quote_feed'],
                    credential_loader=credential_loader,timeout=min(15,remaining()),clock=clock)
                cached[kind]=(payload,receipt);row.update(received_at=receipt['received_at'],raw_sha256=receipt['raw_sha256'])
                # Response metadata is optional; never serialize authentication headers.
                meta=getattr(network,'last_response',{})
                if isinstance(meta,dict):
                    row.update({k:meta[k] for k in ('http_status','roundtrip_seconds','rate_limit','rate_remaining','rate_reset') if k in meta})
            except (urllib.error.HTTPError,urllib.error.URLError,TimeoutError,PermissionError,ValueError) as exc:
                row.update(received_at=clock().isoformat(),error_type=type(exc).__name__)
                code=getattr(exc,'code',None)
                if isinstance(code,int):row['http_status']=code
                if isinstance(exc,PermissionError) or code in (401,403,429):
                    result['reason']='authentication_permission_or_rate_rejected';break
                kind='trades';continue
            row['per_symbol']=metrics()
            if kind=='quotes':
                for symbol,observation in row['per_symbol'].items():
                    stats=result['per_symbol'][symbol];stats['pair_checks']+=1
                    valid=all(observation.get(k,{}).get('valid') for k in ('quotes','trades')) and observation.get('quote_trade_skew_seconds',float('inf'))<=protocol['quote_trade_skew_seconds']
                    stats['pair_rejections']+=int(not valid)
            if remaining()<=0:result['reason']='bounded_wait_timeout';break
            if kind=='trades':
                kind='quotes' if all(row['per_symbol'][s]['trades']['valid'] for s in quotes.SYMBOLS) else 'trades'
                continue
            package=dict(provider='alpaca',feed=protocol['quote_feed'],currency='USD',requests={})
            for name,(data,receipt) in cached.items():package[name]=data;package['requests'][name]=receipt
            try:
                qualified=quotes.validate(package,sealed_at=sealed_at,now=clock(),protocol=protocol,raw_root=folder)
                result.update(status='PASS',reason=None,quote=qualified,source_package=package);break
            except ValueError as exc:
                row['validation_rejection']=str(exc);result['reason']=str(exc);kind='trades'
    finally:
        result.update(completed_at=clock().isoformat(),elapsed_seconds=round(monotonic()-started,6),GET_attempts=counts,
                      deadline_at=end.isoformat(),request_budget_pass=counts<=cfg['max_requests_per_window'])
        for stats in result['per_symbol'].values():
            stats['GET_requests_covering_symbol']=counts
            stats['observed_pair_rejection_rate']=stats['pair_rejections']/stats['pair_checks'] if stats['pair_checks'] else None
        result['deadline_pass']=clock()<=end and monotonic()-started<=cfg['max_wait_seconds']
        if not result['deadline_pass']:
            result.update(status='FAIL',reason='bounded_wait_timeout');result.pop('quote',None);result.pop('source_package',None)
        with (folder/'acquisition.json').open('x') as out:json.dump(result,out,indent=2,allow_nan=False)
        (folder/'acquisition.json').chmod(0o400)
    return result
