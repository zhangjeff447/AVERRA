"""Point-in-time top five issuer exposures for the ETF research debate."""
from contextlib import closing
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlparse

from etf.dual.store import digest
from research.b_evidence import number, verified_archives

FUNDS = {'QQQ':('invesco','dng-api.invesco.com'), 'SMH':('vaneck','www.vaneck.com')}


def issuer_rows(root, reference, cutoff, day):
    base = Path(root)/'engine/state/B'
    path = base/'enriched-source-cache.sqlite'
    if not path.is_file():
        return {}
    # Daily B collects each fund's issuer snapshot independently.
    earliest = (reference-timedelta(days=7)).isoformat()
    results={}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        db.execute('PRAGMA query_only=ON')
        rows=db.execute('SELECT payload,output_hash FROM results WHERE key>=? AND key<? ORDER BY key DESC',
                        (earliest,day+';'))
        for payload,checksum in rows:
            try:
                entry=json.loads(payload)
                if digest(entry)!=checksum:
                    continue
                for fund,(provider,host) in FUNDS.items():
                    snap=entry['input']['holdings'].get(fund)
                    if not snap:
                        continue
                    as_of=date.fromisoformat(snap['as_of'])
                    prior=results.get(fund)
                    if prior and as_of<=date.fromisoformat(prior['as_of']):
                        continue
                    received=datetime.fromisoformat(snap['available_at'])
                    source=entry['artifacts'].get(fund+'_HOLDINGS')
                    if not source:
                        continue
                    raw=Path(source['path']).resolve()
                    if (snap['underlying']!=fund or snap['provider']!=provider or as_of>reference
                        or (cutoff.date()-as_of).days>7 or not received<=cutoff
                        or snap['source_url']!=source['source_url'] or urlparse(snap['source_url']).hostname!=host
                        or source['retrieved_at']!=snap['available_at'] or source['sha256']!=snap['raw_sha256']
                        or not raw.is_relative_to((base/'public-cache').resolve()) or not raw.is_file()
                        or raw.stat().st_size>1_000_000 or sha256(raw.read_bytes()).hexdigest()!=source['sha256']):
                        continue
                    results[fund]=snap
            except (OSError,ValueError,TypeError,KeyError,OverflowError):
                continue
    return results


def issuer_identity(name):
    return ' '.join(re.findall(r'[a-z0-9]+',name.casefold()))


def top_companies(snapshot, count=5):
    grouped={}
    weight_sum=0.
    seen=set()
    for row in snapshot['source_positions']:
        if not row['equity']:
            continue
        ticker,name,weight=row['symbol'],row['name'],row['weight']
        if not isinstance(name,str) or not name.strip() or not ticker or ticker in seen or not number(weight) or weight<0:
            raise ValueError('issuer_holdings_invalid')
        seen.add(ticker)
        weight_sum+=weight
        # Identical publisher issuer names group multiple equity share classes.
        identity=issuer_identity(name)
        group=grouped.setdefault(identity,dict(name=name,symbols=[],weight_pct=0.))
        group['symbols'].append(ticker)
        group['weight_pct']+=100*weight
    if not .95<=weight_sum<=1.01 or len(grouped)<count:
        raise ValueError('issuer_holdings_incomplete')
    return sorted(grouped.values(),key=lambda x:(-x['weight_pct'],x['name']))[:count]


def financial_summary(row, cutoff):
    if not row or not row.get('fiscal_end') or not row.get('earnings_evidence'):
        return {}
    fiscal=date.fromisoformat(row['fiscal_end'])
    if not 0<=(cutoff.date()-fiscal).days<=150:
        return {}
    stats={'fiscal_end':fiscal.isoformat()}
    for label,key,prior in [('eps_yoy_pct','eps','eps_prior'),('revenue_yoy_pct','revenue','revenue_prior')]:
        a,b=row.get(key),row.get(prior)
        if number(a) and number(b) and b>0:
            stats[label]=round((a/b-1)*100,2)
    if number(row.get('fcf_per_share')) and number(row.get('price')) and row['price']>0:
        stats['fcf_yield_pct']=round(100*row['fcf_per_share']/row['price'],2)
    if number(row.get('eps')):
        stats['earnings_per_share']=round(row['eps'],4)
    if number(row.get('capex')) and number(row.get('revenue')) and row['revenue']>0:
        stats['capex_pct_of_revenue']=round(100*row['capex']/row['revenue'],2)
    if len(stats)==1:
        return {}
    stats['filing_basis']='ARCHIVED_ISSUER_FINANCIALS'
    evidence=str(row['earnings_evidence'])
    stats['filing_reference']=evidence.split('|')[-1][:120]
    return stats


def merge_focus(rows):
    if not rows:
        return []
    companies=[]
    funds={}
    for row in rows:
        fund=row['scope'][0]
        facts=row['facts']
        funds[fund]={key:row[key] for key in ('as_of','source_url','raw_sha256')}
        funds[fund].update({key:facts[key] for key in (
            'top_weight_pct','covered_filing_weight_pct','financial_archive_sha256')})
        for company in facts['companies']:
            identity=issuer_identity(company['name'])
            existing=next((c for key,c in companies if fund not in c['weights_pct'] and
                           (key==identity or set(c['symbols']).intersection(company['symbols']))),None)
            if existing is None:
                existing=dict(name=company['name'],symbols=[],weights_pct={},filing=None)
                companies.append((identity,existing))
            existing['symbols']=list(dict.fromkeys(existing['symbols']+company['symbols']))
            existing['weights_pct'][fund]=company['weight_pct']
            filing=company['filing']
            prior=existing['filing'] or {}
            if filing and (filing['fiscal_end'],len(filing))>(prior.get('fiscal_end',''),len(prior)):
                existing['filing']=filing
    return [dict(id='derived:B:top5:combined',role='B',scope=sorted(funds),kind='top_holdings_financials',
        origin_id='derived:fund-issuer-holdings',as_of=max(row['as_of'] for row in rows),
        available_at=max(datetime.fromisoformat(row['available_at']) for row in rows).isoformat(),
        facts=dict(funds=funds,companies=[company for _,company in companies]),
        methodology='Issuer-level absolute fund NAV weights. Each issuer appears once with fund-specific weights. '
                    'Fiscal observations come from verified filings; null indicates unavailable coverage.')]


def focus(root,pair,day):
    try:
        cutoff=datetime.fromisoformat(pair['data_cutoff'])
        reference=date.fromisoformat(pair['b']['date'])
        if cutoff.tzinfo is None or reference>cutoff.date():
            return []
        holdings=issuer_rows(root,reference,cutoff,day)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        return []
    archive=next(verified_archives(root,pair),None)
    output=[]
    for fund,snapshot in holdings.items():
        try:
            companies=top_companies(snapshot)
            archived={}
            facts_sha=None
            if archive:
                _,data,groups,_,_,archive_sha=archive
                rows=data['constituents'][fund]
                expected={name:(weight,price) for name,weight,price in groups[fund]}
                if len(rows)==len(expected) and {row['symbol']:(row['weight'],row['price']) for row in rows}==expected:
                    archived={row['symbol']:row for row in rows}
                    facts_sha=archive_sha
            covered=0.
            for company in companies:
                options=[financial_summary(archived.get(s),cutoff) for s in company['symbols']]
                finance=max(options,key=len)
                if finance:
                    covered+=company['weight_pct']
                company.update(weight_pct=round(company['weight_pct'],4),filing=finance or None)
            output.append(dict(id='derived:B:top5:'+fund,role='B',scope=[fund],kind='top_holdings_financials',
                as_of=snapshot['as_of'],available_at=max(datetime.fromisoformat(snapshot['available_at']),datetime.fromisoformat(archive[1]['snapshot']['available_at'])).isoformat() if facts_sha else snapshot['available_at'],
                origin_id='issuer:'+snapshot['provider']+':'+fund,raw_sha256=snapshot['raw_sha256'],
                source_url=snapshot['source_url'],facts=dict(
                    companies=companies,top_weight_pct=round(sum(x['weight_pct'] for x in companies),2),
                    covered_filing_weight_pct=round(covered,2),financial_archive_sha256=facts_sha),
                methodology='Issuer-level absolute fund NAV weights; identical issuer names grouped; figures are fiscal-period observations from verified archive, not whole-fund forecasts. Null means filing coverage unavailable.'))
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
    return output
