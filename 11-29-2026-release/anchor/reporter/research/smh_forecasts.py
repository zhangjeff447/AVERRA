"""SMH report-only coverage from full issuer holdings and consensus EPS."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
import re
from xml.etree import ElementTree

from valuation_model import number
from valuation_refresh import SMH_HOLDINGS


ECB_URL='https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml'
FOREIGN={
    'ASML': ('US.ASML','EUR','USN070592100',1,'https://www.investor.asml.com/share-information'),
    'SKHY': ('KR.000660','KRW','US78392B2060',0.1,'https://www.skhynix.com/ir/UI-FR-IR03/'),
}


def positions(raw, day):
    data=json.loads(raw)['data']
    observed=datetime.strptime(data['AsOfDate'],'%m/%d/%Y').date()
    if (data['Ticker']!='SMH' or data['BlockId']!=144458 or data['IsTopTen'] is not False
            or not 0<=(day-observed).days<=7
            or any(row['PortfolioTicker']!='SMH' for row in data['Holdings'])):
        raise ValueError('smh_holdings_scope_or_date')
    rows=[(r['Label'].strip(),number(r['Weight']),r.get('ISIN'))
          for r in data['Holdings'] if r['AssetClass']=='Stock']
    if (not 1<=len(rows)<=30 or len({s for s,_,_ in rows})!=len(rows)
            or any(not re.fullmatch('[A-Z]{1,5}',s) or w<=0 for s,w,_ in rows)
            or not 97<=sum(w for _,w,_ in rows)<=100.05):
        raise ValueError('smh_holdings_incomplete')
    return observed,rows


def fx_rates(raw, day):
    if len(raw)>150_000 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('invalid_ecb_response')
    selected={}
    namespace='{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}'
    for row in ElementTree.fromstring(raw).iter(namespace+'Cube'):
        if 'time' not in row.attrib:
            continue
        as_of=date.fromisoformat(row.attrib['time'])
        if not 0<=(day-as_of).days<=4 or selected and as_of<=date.fromisoformat(selected['as_of']):
            continue
        rates={r.attrib['currency']:number(r.attrib['rate']) for r in row}
        if rates['USD']<=0 or rates['KRW']<=0:
            raise ValueError('invalid_ecb_rate')
        selected=dict(as_of=as_of.isoformat(),usd_per_eur=rates['USD'],krw_per_eur=rates['KRW'],
                      source_url=ECB_URL,raw_sha256=sha256(raw).hexdigest())
    if not selected:
        raise ValueError('stale_ecb_rate')
    return selected


def collect(day, public_getter, estimate, known, clock):
    raw=public_getter(SMH_HOLDINGS)
    as_of,rows=positions(raw,day)
    holdings_receipt=dict(as_of=as_of.isoformat(),source_url=SMH_HOLDINGS,
                          available_at=clock().isoformat(),raw_sha256=sha256(raw).hexdigest())
    fx=None
    if any(s in FOREIGN for s,_,_ in rows):
        try:
            fx=fx_rates(public_getter(ECB_URL),day)
            fx['available_at']=clock().isoformat()
        except (OSError,ValueError,TypeError,KeyError,ElementTree.ParseError):
            pass

    def collect_one(row):
        symbol,weight,isin=row
        code,currency,verified_isin,shares,source=FOREIGN.get(symbol,('US.'+symbol,'USD',None,1,None))
        info=dict(weight_pct=weight,quote_symbol=code,isin=isin)
        if verified_isin and verified_isin!=isin:
            return symbol,dict(info,status='SECURITY_IDENTITY_MISMATCH')
        sample=known.get(symbol) if code=='US.'+symbol else None
        sample=sample or estimate(code)
        if not sample:
            return symbol,dict(info,status='NO_CONSENSUS')
        if sample['currency']!=currency:
            return symbol,dict(info,status='CURRENCY_BASIS_UNVERIFIED')
        info.update(fiscal_forecast=sample,ordinary_shares_per_held_share=shares)
        if source:
            info['share_basis_source']=source
        if currency!='USD' and not fx:
            return symbol,dict(info,status='FX_UNAVAILABLE')
        rate=1 if currency=='USD' else fx['usd_per_eur']/(fx['krw_per_eur'] if currency=='KRW' else 1)
        usd=[dict(r,eps=round(r['eps']*shares*rate,6)) for r in sample['periods']]
        if not all(isfinite(r['eps']) for r in usd):
            return symbol,dict(info,status='INVALID_CONVERSION')
        return symbol,dict(info,status='USD_NATIVE' if currency=='USD' else 'USD_CONVERTED',
                           usd_per_held_share=usd)

    with ThreadPoolExecutor(max_workers=4) as pool:
        samples=dict(pool.map(collect_one,rows))
    # Give a short provider interruption one bounded recovery attempt.
    missing=[row for row in rows if samples[row[0]]['status']=='NO_CONSENSUS']
    for row in missing[:2]:
        symbol,result=collect_one(row)
        samples[symbol]=result
    native=sum(r['weight_pct'] for r in samples.values() if r['status']=='USD_NATIVE')
    converted={s:r['weight_pct'] for s,r in samples.items() if r['status']=='USD_CONVERTED'}
    summary=dict(holdings_as_of=as_of.isoformat(),native_usd_pct=round(native,3),
                 usd_equivalent_pct=round(native+sum(converted.values()),3),converted_weight_pct=converted,
                 fx_as_of=fx['as_of'] if fx else None,
                 # Fiscal labels are not dated start/end intervals. Leave the aggregate unavailable.
                 common_12m_status='UNVERIFIED_FISCAL_PERIOD_DATES',
                 common_12m_fund_eps_usd=None,common_12m_fund_forward_pe=None)
    return dict(summary=summary,holdings=holdings_receipt,fx=fx,samples=samples)
