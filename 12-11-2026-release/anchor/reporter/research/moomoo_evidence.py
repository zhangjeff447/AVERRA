"""Quote-read moomoo transport and cached financial observations for Agent B."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from valuation_refresh import atomic_json, due_session, get
from research.smh_forecasts import collect as collect_smh_forecasts, ECB_URL

HOST = 'https://webapi.moomoo.com'
FUNDS = ('QQQ','SMH')
SAMPLE = ('AAPL','NVDA','AVGO')
QUARTERLY_SAMPLE = ('AAPL','NVDA','AVGO','TSM','ASML','AMD','MSFT','AMZN','TXN','ADI','QCOM','KLAC','MU')
SCOPE = 'quote:read'
FRESH_DAYS = 7
QUOTE_ROUTE = re.compile(r'/api/v1\.0/quote/US\.(?:(?:QQQ|SMH|TQQQ)/(?:history-kline|cur-kline)|(?:QQQ|SMH)/etf/top-holdings|'
                         r'(?:AAPL|NVDA|AVGO)/valuation/detail)')
ESTIMATE_REQUEST = re.compile(r'/api/v1\.0/quote/(?:US\.[A-Z]{1,5}|KR\.000660)/financials/estimate'
    r'\?estimate_type=EPS_GAAP&period_type=(?:QUARTERLY&hist_count=1&fut_count=4|ANNUAL&hist_count=2&fut_count=2)')
NEWS_ROUTE = '/api/v1.0/news/by-security'
NEWS_REQUEST = re.compile(re.escape(NEWS_ROUTE)+r'\?code=US\.[A-Z]{1,5}&page_size=5')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(route, *, token=None, refresh=None):
    headers={'Accept':'application/json'}
    body=None
    if refresh is not None:
        if route!='/oauth2/token':
            raise ValueError('invalid_refresh_route')
        headers['Content-Type']='application/x-www-form-urlencoded'
        body=urlencode(refresh).encode()
    elif not token or not (QUOTE_ROUTE.fullmatch(route.split('?',1)[0]) or NEWS_REQUEST.fullmatch(route)
                           or ESTIMATE_REQUEST.fullmatch(route)):
        raise ValueError('invalid_quote_route')
    else:
        headers['Authorization']='Bearer '+token
    with build_opener(NoRedirect()).open(Request(HOST+route,data=body,headers=headers),timeout=5) as response:
        raw=response.read(2_000_001)
    if len(raw)>2_000_000:
        raise ValueError('response_too_large')
    return json.loads(raw),hashlib.sha256(raw).hexdigest()


def token(path, now):
    if path.is_symlink() or stat.S_IMODE(path.stat().st_mode)!=0o600:
        raise ValueError('credential_permissions')
    grant=json.loads(path.read_text())
    if grant['scope']!=SCOPE:
        raise ValueError('quote_only_scope_required')
    if grant['expires_at']>now.timestamp()+60:
        return grant['access_token']
    update,_=fetch('/oauth2/token',refresh=dict(grant_type='refresh_token',
        refresh_token=grant['refresh_token'],client_id=grant['client_id']))
    scopes={s for s in update['scope'].split() if not re.fullmatch(r'accid:(?:[0-9]+|\*)',s)}
    if (scopes!={SCOPE} or update['token_type'].lower()!='bearer'
        or not isinstance(update['access_token'],str) or not update['access_token']
        or type(update['expires_in']) is not int or update['expires_in']<=0):
        raise ValueError('invalid_quote_refresh')
    grant.update(access_token=update['access_token'],expires_at=now.timestamp()+update['expires_in'])
    # The existing private grant is kept private through atomic replacement.
    with NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as f:
        tmp=Path(f.name)
        try:
            json.dump(grant,f);f.flush();tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return grant['access_token']


def positive(value):
    if isinstance(value,bool):
        raise ValueError('invalid_value')
    value=float(value)
    if not isfinite(value) or value<=0:
        raise ValueError('invalid_value')
    return value


def value_facts(data, day, now):
    if data['valuation_type']!=1:
        raise ValueError('expected_pe')
    updated=datetime.fromtimestamp(data['last_update_time'],timezone.utc)
    if not 0<=(now-updated).total_seconds()<=FRESH_DAYS*86400:
        raise ValueError('stale_valuation')
    trend=data['trend']
    dates=set()
    for row in trend['historical_items']:
        observed=date.fromisoformat(row['time_str'])
        if observed<=day:
            try:
                positive(row['value'])
            except (ValueError,TypeError):
                continue
            dates.add(observed)
    if not dates or (day-max(dates)).days>3:
        raise ValueError('no_recent_pe_observation')
    try:
        pct=float(trend['valuation_percentile'])
    except (KeyError,TypeError,ValueError):
        pct=-1
    months=len({(d.year,d.month) for d in dates})
    return dict(pe=positive(trend['current_value']),forward_pe=positive(trend['forward_value']),
        vendor_percentile_pct=pct if 0<=pct<=100 and months>=36 else None,
        history_months=months,last_pe_date=max(dates).isoformat(),
        source_updated_at=updated.isoformat())


def forecast_facts(data):
    if data['period_type']!='ANNUAL' or data['currency']!='USD':
        raise ValueError('forecast_basis_unverified')
    rows=sorted(data['future_estimates'],key=lambda r:r['fiscal_year'])[:2]
    if len(rows)!=2 or rows[1]['fiscal_year']!=rows[0]['fiscal_year']+1:
        raise ValueError('missing_consecutive_fiscal_years')
    return [dict(fiscal_year=r['fiscal_year'],eps=positive(r['consensus_mean']),
                 analysts=int(positive(r['num_analysts']))) for r in rows]


def quarterly_facts(data):
    if data['period_type']!='QUARTERLY' or data['currency'] not in ('USD','EUR','KRW'):
        raise ValueError('quarterly_basis_unverified')
    periods={}
    for row in data['future_estimates']:
        year,quarter=row['fiscal_year'],row['fiscal_quarter']
        eps=float(row['consensus_mean'])
        analysts=row['num_analysts']
        if (type(year) is not int or type(quarter) is not int or not 1<=quarter<=4 or not isfinite(eps)
                or type(analysts) is not int or analysts<=0 or row.get('currency',data['currency'])!=data['currency']):
            continue
        index=year*4+quarter
        if index in periods:
            raise ValueError('duplicate_fiscal_quarter')
        periods[index]=dict(period=f'{year}/Q{quarter}',eps=eps,analysts=analysts)
    keys=sorted(periods)[:4]
    if len(keys)!=4 or keys[-1]-keys[0]!=3:
        raise ValueError('missing_four_consecutive_fiscal_quarters')
    return dict(currency=data['currency'],periods=[periods[k] for k in keys],
        status='ISSUER_FISCAL_FORECAST_ONLY',calendar_horizon_verified=False)


def capture(folder, day, now, *, getter=fetch, public_getter=get, clock=lambda:datetime.now(timezone.utc)):
    access=token(folder/'grant.json',now)
    raw={};failures={}

    def obtain(symbol,endpoint,params,parser,*,tag='',market='US'):
        route='/api/v1.0/quote/'+market+'.'+symbol+'/'+endpoint+('?' + urlencode(params) if params else '')
        key=(symbol if market=='US' else market+'.'+symbol)+'/'+endpoint+tag
        try:
            body,sha=getter(route,token=access)
            if body.get('ret_code')!=0:
                raise ValueError('provider_error')
            value=parser(body['data'])
            raw[key]=dict(route=route,sha256=sha,fetched_at=clock().isoformat(),body=body)
            failures.pop(key,None)
            return value
        except (OSError,ValueError,TypeError,KeyError,OverflowError):
            failures[key]='UNAVAILABLE'
            return None

    values={}
    for symbol in SAMPLE:
        value=obtain(symbol,'valuation/detail',dict(valuation_type=1,interval_type=4),
                     lambda d:value_facts(d,day,clock()))
        if value:
            estimates=obtain(symbol,'financials/estimate',dict(estimate_type='EPS_GAAP',
                period_type='ANNUAL',hist_count=2,fut_count=2),forecast_facts)
            if estimates:
                value['analyst_annual_eps_forecasts']=estimates
            values[symbol]=value
    facts={}
    quarterly={}
    for symbol in FUNDS:
        def close(data):
            rows=[r for r in data['kline_list'] if str(r['date'])==day.strftime('%Y%m%d')]
            if len(rows)!=1:
                raise ValueError('missing_completed_session')
            row=rows[0];price=positive(row['close'])
            if not positive(row['low'])<=price<=positive(row['high']):
                raise ValueError('close_outside_bar')
            positive(row['volume'])
            return price

        def holdings(data):
            stamp=datetime.fromtimestamp(data['update_time']/1000,timezone.utc).date()
            if not 0<=(day-stamp).days<=FRESH_DAYS or not 1<=len(data['items'])<=10:
                raise ValueError('invalid_holdings_date_or_count')
            weights={r['code']:positive(r['holding_rate']) for r in data['items']}
            if len(weights)!=len(data['items']) or sum(weights.values())>100:
                raise ValueError('invalid_holdings_weights')
            return stamp.isoformat(),weights

        closing=obtain(symbol,'history-kline',dict(start=(day-timedelta(days=6)).isoformat(),
                       end=day.isoformat(),ktype=2,autype=0,num=7),close)
        top=obtain(symbol,'etf/top-holdings',{},holdings)
        if closing is not None:
            facts[symbol]=dict(close_usd=closing,scope='ETF_CLOSE')
            if top:
                stamp,weights=top
                for s in QUARTERLY_SAMPLE:
                    if 'US.'+s in weights and s not in quarterly:
                        quarterly[s]=obtain(s,'financials/estimate',dict(estimate_type='EPS_GAAP',
                            period_type='QUARTERLY',hist_count=1,fut_count=4),quarterly_facts,tag=':quarterly')
                estimates={s:dict(quarterly[s],weight_pct=weights['US.'+s])
                           for s in QUARTERLY_SAMPLE if 'US.'+s in weights and quarterly.get(s)}
                facts[symbol].update(quarterly_eps_sample=estimates,
                    quarterly_eps_usd_sample_weight_pct=round(sum(r['weight_pct'] for r in estimates.values()
                                                                    if r['currency']=='USD'),3))
                rows={s:dict(values[s],weight_pct=weights['US.'+s]) for s in values if 'US.'+s in weights}
                facts[symbol].update(holdings_date=stamp,covered_weight_pct=round(sum(r['weight_pct'] for r in rows.values()),3),
                                     sampled_constituents=rows)
    if set(facts)!=set(FUNDS):
        raise ValueError('missing_verified_close')
    smh_forecasts=None
    if facts['SMH'].get('holdings_date'):
        def estimate(code):
            market,symbol=code.split('.',1)
            return obtain(symbol,'financials/estimate',dict(estimate_type='EPS_GAAP',
                period_type='QUARTERLY',hist_count=1,fut_count=4),quarterly_facts,tag=':quarterly',market=market)
        try:
            smh_forecasts=collect_smh_forecasts(day,public_getter,estimate,quarterly,clock)
            facts['SMH']['quarterly_eps_expansion']=smh_forecasts['summary']
        except (OSError,KeyError,TypeError,ValueError,OverflowError):
            failures['SMH/issuer-forecast-expansion']='UNAVAILABLE'
    payload=dict(as_of=day.isoformat(),available_at=clock().isoformat(),facts=facts,raw=raw,failures=failures)
    if smh_forecasts:
        payload['smh_forecasts_audit']=smh_forecasts
    atomic_json(folder/'latest.json',payload)
    return dict(status='MOOMOO_REPORT_SNAPSHOT_READY',symbols=sorted(facts))


def tick(root, now):
    folder=Path(root)/'state/moomoo'
    if not (folder/'grant.json').is_file():
        return
    day=due_session(now)
    if day is None:
        return
    try:
        # Claim before transport. Failed attempts preserve the previous snapshot.
        with (folder/f'{day}.attempt').open('x'):
            pass
    except FileExistsError:
        return
    except OSError as error:
        return dict(status='MOOMOO_SNAPSHOT_UNAVAILABLE',reason=type(error).__name__)
    try:
        return capture(folder,day,now)
    except (OSError,ValueError,TypeError,KeyError,OverflowError) as error:
        return dict(status='MOOMOO_SNAPSHOT_UNAVAILABLE',reason=type(error).__name__)


def evidence(root, pair):
    try:
        path=Path(root)/'state/moomoo/latest.json'
        raw=path.read_bytes()
        snapshot=json.loads(raw)
        cutoff=datetime.fromisoformat(pair['data_cutoff'])
        received=datetime.fromisoformat(snapshot['available_at'])
        observed=date.fromisoformat(snapshot['as_of'])
        reference=date.fromisoformat(pair['b']['date'])
        if not (received<=cutoff and 0<=(reference-observed).days<=FRESH_DAYS):
            return []
        sha=hashlib.sha256(raw).hexdigest()
        facts=snapshot['facts']
        expansion=snapshot.get('smh_forecasts_audit')
        if expansion and 'SMH' in facts:
            sample=dict(facts['SMH'])
            sample.pop('quarterly_eps_sample',None)
            sample.pop('quarterly_eps_usd_sample_weight_pct',None)
            sample['quarterly_eps_usd_by_issuer']={
                symbol:[row['weight_pct'],[r['period'] for r in row['usd_per_held_share']],
                        [r['eps'] for r in row['usd_per_held_share']],[r['analysts'] for r in row['usd_per_held_share']]]
                for symbol,row in expansion['samples'].items() if 'usd_per_held_share' in row
            }
            sample['quarterly_eps_columns']=['NAV weight pct','issuer fiscal quarters','USD EPS per held share','analyst counts']
            facts=dict(facts,SMH=sample)
        return [dict(id='derived:B:moomoo:'+s,role='B',scope=[s],kind='b_report_only_derived',
                     origin_id='provider:moomoo',raw_sha256=sha,as_of=snapshot['as_of'],
                     available_at=snapshot['available_at'],facts=facts[s],
                     sources=['https://open.moomoo.com/api/quote/valuation/detail',
                              'https://open.moomoo.com/api/quote/financials/quote-financials-estimate']
                             + ([snapshot['smh_forecasts_audit']['holdings']['source_url'],ECB_URL]
                                if s=='SMH' and snapshot.get('smh_forecasts_audit') else []),
                     methodology='ETF unadjusted completed daily close, with separately identified sampled holdings. '
                                 'Forward PE horizon is vendor-defined and unverified. Fiscal EPS forecasts are issuer-level; '
                                 'issuer fiscal quarter labels are not validated calendar quarter-end dates. '
                                 'SMH FX-translated EPS uses dated reference rates, not forecast FX.',
                     countercheck='Use as provider context only; never extrapolate sampled constituent PE, '
                                  'forecast growth or historical percentile to the ETF or infer a PEG. '
                                  'SMH expanded EPS is issuer-level; do not aggregate it across unmatched fiscal periods.')
                for s in FUNDS if s in facts]
    except (OSError,ValueError,KeyError,TypeError):
        return []
