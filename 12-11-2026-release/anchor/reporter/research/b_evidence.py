"""Convert archived public financials into report-only, citable B evidence."""
from datetime import date, datetime
import gzip
import hashlib
import json
from math import isfinite
from pathlib import Path
import re

from valuation_model import holdings, inventory_days


MIN_WEIGHT = 70
SEMI = 'https://www.semi.org/en/products-services/market-data/historical-billings'
EDGAR = 'https://www.sec.gov/search-filings/edgar-application-programming-interfaces'
ISSUERS = {
    'QQQ': 'https://www.invesco.com/qqq-etf/en/about.html',
    'SMH': 'https://www.vaneck.com/us/en/investments/semiconductor-etf-smh/holdings',
}
SYMBOLS = ('QQQ', 'SMH')


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def weighted(rows, fields, calculation):
    valid = [r for r in rows if all(number(r.get(k)) for k in fields)]
    weight = sum(r['weight'] for r in valid)
    if weight < MIN_WEIGHT:
        return None
    means = [sum(r['weight'] * r[k] / r['price'] for r in valid) / weight for k in fields]
    value = calculation(*means)
    if value is not None and isfinite(value):
        return dict(value=round(value, 4), nav_coverage_pct=round(min(100, weight), 2))


def cached_inventory(work, archive, rows, as_of):
    """Use older local SEC cache entries only when their receipts match the archive."""
    index = json.loads((work/'company-index.json').read_text())
    if index['receipt'] != archive['source_receipts']['SEC company index']:
        return
    mapping = {x['ticker']: x['cik_str'] for x in index['data'].values()}
    for row in rows:
        if 'inventory_days_yoy_pct' in row or not row.get('fiscal_end'):
            continue
        cik = mapping.get(row['symbol'])
        receipt = archive['sec_receipts'].get(str(cik))
        if not receipt or not isinstance(cik, int):
            continue
        try:
            with gzip.open(work/'cache'/f'{cik}.json.gz','rb') as handle:
                payload = json.loads(handle.read(6000001))
            if payload['cik'] != cik or payload['receipt'] != receipt:
                continue
            row.update(inventory_days(payload['tags'],as_of,date.fromisoformat(row['fiscal_end'])))
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
            continue


def metrics(rows):
    positive_inverse = lambda x: 1/x if x > 0 else None
    result = {
        'covered_trailing_pe': weighted(rows, ('eps',), positive_inverse),
        'covered_price_to_sales': weighted(rows, ('revenue_per_share',), positive_inverse),
        'covered_fcf_yield_pct': weighted(rows, ('fcf_per_share',), lambda x: x*100),
        'covered_paired_eps_growth_pct': weighted(
            rows, ('eps','eps_prior'), lambda now, prior: (now/prior-1)*100 if prior>0 else None),
    }
    return {k:v for k,v in result.items() if v is not None}


def verified_archives(root, pair):
    work = Path(root)/'state/valuation'
    try:
        cutoff = datetime.fromisoformat(pair['data_cutoff'])
        reference = date.fromisoformat(pair['b']['date'])
        if cutoff.tzinfo is None or reference > cutoff.date():
            return None
    except (KeyError, ValueError, TypeError):
        return None
    for path in sorted((work/'results').glob('*.json'),reverse=True):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}-\d+\.json',path.name):
            continue
        try:
            market_day = date.fromisoformat(path.name[:10])
        except ValueError:
            continue
        if market_day > reference:
            continue
        if (cutoff.date()-market_day).days > 7:
            break
        try:
            with path.open('rb') as handle:
                raw = handle.read(1000001)
            if len(raw)>1000000:
                continue
            archive = json.loads(raw)
            snap = archive['snapshot']
            as_of, groups = holdings(archive['holdings']['QQQ'],archive['holdings']['SMH'])
            published = datetime.fromisoformat(snap['available_at'])
            if (snap['scope']!='REPORT_ONLY' or snap['model']!='DCF_FCF_V1'
                or snap['as_of']!=as_of.isoformat() or snap['market_as_of']!=market_day.isoformat()
                or not as_of<=market_day<=reference or (cutoff.date()-as_of).days>7
                or published.tzinfo is None or not market_day<=published.date() or published>cutoff):
                continue
            receipts = [archive['source_receipts'][s+' holdings'] for s in SYMBOLS]
            receipts += [archive['source_receipts'][s+' close'] for s in SYMBOLS]
            receipts += list(archive['sec_receipts'].values())
            if not archive['sec_receipts'] or any(
                not re.fullmatch(r'[0-9a-f]{64}',r['sha256'])
                or not as_of<=datetime.fromisoformat(r['received_at']).date()
                or datetime.fromisoformat(r['received_at'])>published for r in receipts
            ):
                continue
            sha = hashlib.sha256(raw).hexdigest()
            yield work,archive,groups,as_of,market_day,sha
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
            continue
    return None


def supplement(root,pair):
    for archive in verified_archives(root,pair):
        try:
            return records(*archive)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,ArithmeticError):
            continue
    return []


def records(work, archive, groups, as_of, market_day, sha):
    snap = archive['snapshot']
    output=[]
    for symbol in SYMBOLS:
        expected = {n:(w,p) for n,w,p in groups[symbol]}
        rows = [dict(r) for r in archive['constituents'][symbol]]
        if len(rows)!=len(expected) or {r['symbol']:(r['weight'],r['price']) for r in rows}!=expected:
            raise ValueError('archived_holdings_mismatch')
        for r in rows:
            if not r.get('fiscal_end'):
                r['eps'] = r['eps_prior'] = None  # unverified fiscal basis
            r['revenue_per_share'] = (r['revenue']/r['diluted_shares'] if number(r.get('revenue'))
                and number(r.get('diluted_shares')) and r['diluted_shares']>0 else None)
        facts = metrics(rows)
        v = snap['symbols'][symbol]
        if all(number(v.get(k)) for k in ('price','low','center','high','cashflow_coverage','discount','terminal_growth')) and (
            0<v['low']<=v['center']<=v['high'] and v['price']>0 and 85<=v['cashflow_coverage']<=100
            and 0<v['terminal_growth']<v['discount']<1 and len(v['growth_scenarios'])==3
            and all(number(x) for x in v['growth_scenarios'])
            and (v['market_implied_growth'] is None or number(v['market_implied_growth']))
        ):
            facts['dcf_scenario']={k:v[k] for k in ('price','low','center','high','cashflow_coverage','discount',
                                                      'growth_scenarios','terminal_growth','market_implied_growth')}
        if symbol=='SMH':
            try:
                cached_inventory(work,archive,rows,as_of)
            except (OSError, ValueError, TypeError, KeyError):
                pass
            covered = [r for r in rows if number(r.get('inventory_days_yoy_pct'))]
            weight = sum(r['weight'] for r in covered)
            facts['inventory_proxy'] = dict(nav_coverage_pct=round(weight,2), issuers=len(covered),
                status='PARTIAL_SMH_HOLDINGS_PROXY' if weight>=MIN_WEIGHT else 'COVERAGE_INSUFFICIENT')
            if weight>=MIN_WEIGHT:
                facts['inventory_proxy']['value_pct'] = round(sum(
                    r['weight']*r['inventory_days_yoy_pct'] for r in covered)/weight,2)
        output.append(dict(id='derived:B:'+symbol,role='B',scope=[symbol]+(['TQQQ'] if symbol=='QQQ' else []),
            kind='b_report_only_derived',as_of=as_of.isoformat(), market_as_of=market_day.isoformat(),
            available_at=snap['available_at'],raw_sha256=sha,origin_id=None,
            sources=[ISSUERS[symbol],EDGAR] + (
                ['https://investor.tsmc.com/english/quarterly-results/2026/q3',
                 'https://www.asml.com/en/investors/financial-results'] if symbol=='SMH' else []),facts=facts,
            gaps=dict(forward_pe='Already in sealed B issuer context when dated' if symbol=='QQQ' else 'Comparable SMH forward consensus not admitted',
                peg='Comparable forward PE and forward growth absent in archive',
                pe_percentile='Requires 36 comparable monthly observations',
                book_to_bill='SEMI discontinued North America bookings series after 2016: '+SEMI if symbol=='SMH' else 'Not applicable'),
            methodology='Weights and prices from issuer holdings. Ratios invert covered weighted earnings or sales yields; paired trailing EPS growth uses the same holdings and prices on both sides, not forward or historical index growth. Inventory uses covered issuer fiscal inventory / trailing cost x 365, weighted YoY change. DCF is sensitivity context.',
            countercheck='Check coverage, fiscal periods, cash flow conversion and sensitivity. Inventory is a holdings proxy, not global inventory or book-to-bill. For TQQQ, QQQ context only, not a TQQQ valuation.',
            origin_assurance='Derived from the same public holdings, filings and available supplemental facts; overlapping upstream sources are not independent corroboration.'))
    return output
