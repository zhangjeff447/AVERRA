"""ETF valuation on date-aligned public holdings and reported cash flows."""
from datetime import date, datetime, timedelta
from math import isfinite

ANNUAL = (350, 380)
REVENUE = ('RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet',
           'RevenueFromContractWithCustomerIncludingAssessedTax')
CAPEX = ('PaymentsToAcquirePropertyPlantAndEquipment', 'PaymentsToAcquireProductiveAssets',
         'PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets')


def facts(tags, field, unit, as_of):
    rows = tags.get(field, {}).get('units', {}).get(unit, [])
    out = {}
    for row in rows:
        if 'start' not in row or row['form'] not in ('10-K', '10-K/A', '10-Q', '10-Q/A', '20-F', '40-F'):
            continue
        start, end, filed = map(date.fromisoformat, (row['start'], row['end'], row['filed']))
        if end > as_of or filed > as_of:
            continue
        key = (start, end)
        if key not in out or row['filed'] >= out[key]['filed']:
            out[key] = row
    return out


def ttm(rows, last=None):
    """Prefer directly reported 12 months, else FY + current YTD − prior YTD."""
    if not rows:
        return None
    end = last or max(b for _, b in rows)
    candidates = sorted([(a, row) for (a, b), row in rows.items() if b == end])
    for start, current in candidates:
        days = (end - start).days + 1
        if ANNUAL[0] <= days <= ANNUAL[1]:
            return current['val'], [current], end
        if not 75 <= days <= 295:
            continue
        annual = [(a, b, row) for (a, b), row in rows.items()
                  if b + timedelta(days=1) == start and ANNUAL[0] <= (b-a).days+1 <= ANNUAL[1]]
        for a, b, full_year in annual:
            prior = [(abs((old_end-a).days + 1 - days), row)
                     for (old_start, old_end), row in rows.items()
                     if old_start == a and old_end <= b and abs((old_end-a).days + 1 - days) <= 7]
            if not prior:
                continue
            _, old = min(prior, key=lambda pair: pair[0])
            return full_year['val'] + current['val'] - old['val'], [full_year, current, old], end
    return None


def metric(tags, fields, unit, as_of, end=None):
    values = [ttm(facts(tags, field, unit, as_of), end) for field in fields]
    return max((item for item in values if item), key=lambda item: item[2], default=None)


def evidence(result):
    if result is None:
        return None
    return '|'.join(f"{row['start']}/{row['end']}@{row['filed']}:{row['accn']}" for row in result[1])


# Only manually verified corporate actions. Latest post-split comparative
# filing facts are already restated, so adjust individual source facts.
SPLITS = {'BKNG': ('2026-04-02', 25), 'CRWD': ('2026-07-02', 4),
          'KLAC': ('2026-06-12', 10), 'NFLX': ('2025-11-17', 10),
          'ORLY': ('2025-06-10', 15), 'FAST': ('2025-05-22', 2)}


def inventory_days(tags, as_of, end):
    """Fiscal-period-end inventory divided by trailing annual cost of sales."""
    rows = {}
    for item in tags.get('InventoryNet', {}).get('units', {}).get('USD', []):
        if item['form'] not in ('10-K','10-K/A','10-Q','10-Q/A'):
            continue
        observed, filed = date.fromisoformat(item['end']), date.fromisoformat(item['filed'])
        if observed <= end and filed <= as_of and isfinite(item['val']) and item['val'] > 0:
            if observed not in rows or item['filed'] >= rows[observed]['filed']:
                rows[observed] = item
    if end not in rows:
        return {}
    prior_dates = sorted((d for d in rows if ANNUAL[0] <= (end-d).days <= ANNUAL[1]),
                         key=lambda d: (abs((end-d).days-365),d))
    if not prior_dates:
        return {}
    prior = prior_dates[0]
    for tag in ('CostOfRevenue','CostOfGoodsAndServicesSold','CostOfGoodsSold'):
        cost = facts(tags,tag,'USD',as_of)
        current, past = ttm(cost,end), ttm(cost,prior)
        if not current or not past or not all(isfinite(r[0]) and r[0]>0 for r in (current,past)):
            continue
        current_days = 365*rows[end]['val']/current[0]
        prior_days = 365*rows[prior]['val']/past[0]
        change = (current_days/prior_days-1)*100
        if isfinite(change):
            return dict(inventory_days_yoy_pct=change,inventory_days_current=current_days,
                inventory_days_prior=prior_days,inventory_evidence=[rows[d]['accn'] for d in (end,prior)],
                cost_evidence=[evidence(current),evidence(past)],cost_tag=tag)
    return {}


def us_metrics(tags, symbol, as_of):
    # A new split needs a reviewed per-share conversion before using this issuer.
    for tag, definition in tags.items():
        if 'StockSplitConversionRatio' in tag and any(
                '2026-11-04'<row['end']<=as_of.isoformat() and row['filed']<=as_of.isoformat()
                for unit in definition['units'].values() for row in unit):
            return {'gap':'unreviewed_split'}
    eps_rows = facts(tags, 'EarningsPerShareDiluted', 'USD/shares', as_of)
    if symbol in SPLITS:
        split_day, split_ratio = SPLITS[symbol]
        eps_rows = {period: dict(row, val=row['val']/split_ratio)
                    if row['filed'] < split_day else row for period, row in eps_rows.items()}
    eps = ttm(eps_rows)
    if not eps or (as_of-eps[2]).days > 150:
        return {'gap': 'fresh_diluted_EPS_unavailable'}
    end = eps[2]
    prev_dates = sorted({b for _, b in eps_rows
                         if ANNUAL[0] <= (end-b).days <= ANNUAL[1]},
                         key=lambda d: abs((end-d).days-365))
    prior = ttm(eps_rows, prev_dates[0]) if prev_dates and symbol not in ('HON','HONA') else None
    revenue = metric(tags, REVENUE, 'USD', as_of, end)
    prior_revenue = metric(tags, REVENUE, 'USD', as_of, prior[2]) if prior else None
    cfo = metric(tags, ('NetCashProvidedByUsedInOperatingActivities',), 'USD', as_of, end)
    capex = metric(tags, CAPEX, 'USD', as_of, end)
    share_rows = facts(tags, 'WeightedAverageNumberOfDilutedSharesOutstanding', 'shares', as_of)
    candidates = [(b-a, row) for (a,b), row in share_rows.items()
                  if b == end and 75 <= (b-a).days <= 380 and row['val'] > 0]
    current_shares = None
    if candidates:
        _, share_row = min(candidates, key=lambda item: item[0])
        current_shares = share_row['val']
        if symbol in SPLITS and share_row['filed'] < split_day:
            current_shares *= split_ratio
    try:
        inventory = inventory_days(tags,as_of,end)
    except (ArithmeticError,KeyError,TypeError,ValueError):
        inventory = {}
    return dict(eps=eps[0], eps_prior=prior[0] if prior else None, fiscal_end=end.isoformat(),
                bank_like=any(date.fromisoformat(row['end']) >= as_of-timedelta(days=400)
                              for unit in tags.get('Deposits', {}).get('units', {}).values() for row in unit),
                revenue=revenue[0] if revenue else None, revenue_prior=prior_revenue[0] if prior_revenue else None,
                cfo=cfo[0] if cfo else None, capex=capex[0] if capex else None,
                fcf_per_share=(cfo[0]-capex[0])/current_shares if cfo and capex and current_shares and capex[0]>=0 else None,
                diluted_shares=current_shares, earnings_evidence=evidence(eps), prior_evidence=evidence(prior),
                revenue_evidence=evidence(revenue), cfo_evidence=evidence(cfo), capex_evidence=evidence(capex),
                **inventory)


# TSM's 2025Q4 and 2026Q1–Q3 management reports. Exchange-rate equivalents
# come from reported USD EPS/ADR divided by NT$ EPS/common share.
TSM_QUARTERS = [(19.50, 3.14, 368.60), (22.08, 3.49, 348.21),
                (27.25, 4.31, 287.36), (29.43, 4.60, 476.56)]
MANUAL = {
    'TSM': dict(eps=sum(adr for _,adr,_ in TSM_QUARTERS), eps_prior=10.65-3.14+2.24,
                fcf_per_share=sum(fcf*1e9*adr/nt for nt,adr,fcf in TSM_QUARTERS)/25.932e9,
                fiscal_end='2026-09-30', earnings_evidence='TSMC 4Q25 / 1Q26 / 2Q26 / 3Q26 reports, USD per ADR'),
    'ASML': dict(eps=(7.35+7.15+7.59+12.95)*1.1267,
                 fiscal_end='2026-09-30', earnings_evidence='ASML quarterly basic EUR EPS translated at ECB 2026-11-04 USD/EUR'),
    'SKHY': dict(eps=18.02, earnings_evidence='Citi ADR depositary / FactSet reported USD EPS, 10 ADR = 1 ordinary, supplemental; calendar basis not independently reconstructed'),
}


TERMINAL_GROWTH = .035


def pv(fcf, growth, discount):
    """Five years at growth, five-year fade to terminal growth, then perpetuity."""
    value = 0.
    for year in range(1,11):
        rate = growth if year <= 5 else growth + (TERMINAL_GROWTH-growth)*(year-5)/5
        fcf *= 1+rate
        value += fcf/(1+discount)**year
    terminal = fcf*(1+TERMINAL_GROWTH)/(discount-TERMINAL_GROWTH)/(1+discount)**10
    return value+terminal


def implied_growth(fcf, price, discount):
    low, high = -.20, .80
    if not pv(fcf,low,discount) <= price <= pv(fcf,high,discount):
        raise ValueError('price_outside_model_range')
    for _ in range(60):
        middle = (low+high)/2
        if pv(fcf,middle,discount)<price:
            low=middle
        else:
            high=middle
    return (low+high)/2


SYMBOLS = ('QQQ','SMH','VOO')
# VOO (added 2026-12-06): S&P 500 weights from SPY's daily holdings (same index). It is optional: a day
# without usable S&P 500 data leaves VOO out of the snapshot ("待核实") and never holds back QQQ / SMH.
OPTIONAL = ('VOO',)
SCENARIOS = {
    'QQQ': (0.10, (0.10, 0.18, 0.26)),
    'SMH': (0.049 + 2.07 * 0.0414, (0.12, 0.22, 0.32)),
    'VOO': (0.049 + 1.00 * 0.0414, (0.06, 0.10, 0.14)),     # same rate rule as SMH with beta 1
}
# In the broad index, banks and brokers (filers with deposit liabilities) have operating cash flow driven
# by their balance sheets, not free cash flow; they count as uncovered weight (VOO only).
# Any fund: a per-share cash-flow yield outside this range is a data error (share units, a spin-off or a
# split the filings have not caught up with), e.g. SNDK +111 % in Dec 2026; it counts as uncovered.
YIELD_RANGE = (-0.20, 0.25)
MIN_CASHFLOW_COVERAGE = 85.0
# The broad index has weight that free cash flow cannot price by design (banks and brokers, ~4–5 %) or
# that the filings do not give per share (Berkshire and Visa share classes); the uncovered rest is
# assumed to yield like the covered part, and the report shows the coverage.
MIN_CASHFLOW_COVERAGE_BY = {'VOO': 75.0}
# The reviewed foreign-company observations use issuer-specific per-ADR inputs.
# They expire independently of daily quote refreshes.
MANUAL_AVAILABLE = date(2026, 11, 5)
MANUAL_EXPIRY = {'TSM':date(2027,1,15), 'ASML':date(2027,1,15), 'SKHY':date(2026,12,5)}


def number(raw):
    if isinstance(raw,bool):
        raise ValueError('invalid_number')
    value = float(str(raw).replace(',','').replace('$',''))
    if not isfinite(value):
        raise ValueError('invalid_number')
    return value


def holdings(qqq, smh):
    smh = smh['data']
    if (qqq['cusip'] != '46090E103' or qqq['totalNumberOfHoldings'] != len(qqq['holdings'])
            or smh['Ticker'] != 'SMH' or smh['IsTopTen'] is not False
            or any(row['PortfolioTicker']!='SMH' for row in smh['Holdings'])):
        raise ValueError('holdings_identity_or_completeness')
    day = date.fromisoformat(qqq['effectiveBusinessDate'])
    if day != datetime.strptime(smh['AsOfDate'],'%m/%d/%Y').date():
        raise ValueError('holdings_dates_unaligned')
    rows = {
        'QQQ': [(r['ticker'],number(r['percentageOfTotalNetAssets']),
                 number(r['marketValueBase'])/number(r['units']))
                for r in qqq['holdings'] if r['securityTypeCode'] in ('COM','ADR')],
        'SMH': [(r['Label'].strip(),number(r['Weight']),number(r['MV'])/number(r['Shares']))
                for r in smh['Holdings'] if r['AssetClass']=='Stock'],
    }
    for group in rows.values():
        if (len({s for s,_,_ in group}) != len(group)
                or any(not s or w<=0 or p<=0 for s,w,p in group)
                or not 97 <= sum(w for _,w,_ in group) <= 101):
            raise ValueError('holdings_weights_invalid')
    return day, rows


def spy_holdings(sheet, qqq_rows, day):
    """S&P 500 constituents for VOO from SPY's daily holdings workbook (rows of cell strings).
    The file has weights and shares but no prices: SPY's net assets follow from the names it shares
    with QQQ's holdings of the same day (median of shares × QQQ price ÷ weight), and every
    holding's price from its weight, shares and those net assets."""
    meta = {r[0]: r[1] for r in sheet[:6] if len(r) > 1}
    if meta.get('Ticker Symbol:') != 'SPY':
        raise ValueError('spy_identity')
    as_of = datetime.strptime(meta['Holdings:'].removeprefix('As of ').strip(), '%d-%b-%Y').date()
    if as_of != day:
        raise ValueError('spy_holdings_date_unaligned')
    head = next(i for i, r in enumerate(sheet) if r[:2] == ['Name', 'Ticker'])
    cols = sheet[head]
    raw = []
    for r in sheet[head+1:]:
        row = dict(zip(cols, r))
        ticker = (row.get('Ticker') or '').strip()
        if not ticker or ticker == '-' or row.get('Local Currency') != 'USD':
            continue
        weight, shares = number(row['Weight']), number(row['Shares Held'])
        if weight > 0 and shares > 0:
            raw.append((ticker.replace('.', '-'), weight, shares))
    qqq = {s: p for s, _, p in qqq_rows}
    navs = sorted(shares*qqq[s]/(weight/100) for s, weight, shares in raw if s in qqq and weight >= 0.2)
    if len(navs) < 10:
        raise ValueError('spy_qqq_overlap_too_small')
    nav = navs[len(navs)//2]
    if sorted(abs(n/nav-1) for n in navs)[len(navs)//2] > 0.005:
        raise ValueError('spy_qqq_prices_unaligned')
    rows = [(s, weight, weight/100*nav/shares) for s, weight, shares in raw]
    if (len({s for s, _, _ in rows}) != len(rows) or len(rows) < 450
            or not 97 <= sum(w for _, w, _ in rows) <= 101):
        raise ValueError('spy_holdings_weights_invalid')
    return rows


def close_prices(raw, symbol, days):
    data = raw['data']
    if data['symbol'] != symbol or raw['status']['rCode'] != 200:
        raise ValueError('quote_identity')
    closes = {}
    for row in data['tradesTable']['rows']:
        day = datetime.strptime(row['date'],'%m/%d/%Y').date()
        if day in days:
            close, low, high = (number(row[key]) for key in ('close','low','high'))
            if day in closes or not 0 < low <= close <= high or number(row['volume']) <= 0:
                raise ValueError('quote_invalid')
            closes[day] = close
    if closes.keys()!=days:
        raise ValueError('missing_completed_close')
    return closes


def value_group(symbol, group, source_facts, closes, as_of, market_day, *, observed_day):
    rows = []
    for name, weight, price in group:
        item = source_facts.get(name)
        if name in MANUAL:
            item = MANUAL[name] if MANUAL_AVAILABLE<=observed_day<=MANUAL_EXPIRY[name] else None
        rows.append(dict(symbol=name, weight=weight, price=price, **(item or {})))
    covered = [r for r in rows if r.get('fcf_per_share') is not None and isfinite(r['fcf_per_share'])
               and YIELD_RANGE[0] <= r['fcf_per_share']/r['price'] <= YIELD_RANGE[1]]
    if symbol == 'VOO':
        covered = [r for r in covered if not r.get('bank_like')]
    coverage = sum(r['weight'] for r in covered)
    if not MIN_CASHFLOW_COVERAGE_BY.get(symbol, MIN_CASHFLOW_COVERAGE) <= coverage <= 101:
        raise ValueError(f'{symbol}_cashflow_coverage_{coverage:.1f}')
    known_yield = sum(r['weight']*r['fcf_per_share']/r['price'] for r in covered)
    fcf = closes[symbol][as_of]*known_yield/coverage
    if not isfinite(fcf) or fcf <= 0:
        raise ValueError(f'{symbol}_cashflow_invalid')
    rate, growths = SCENARIOS[symbol]
    prices = [pv(fcf,g,rate) for g in growths]
    if not all(isfinite(price) and price>=1 for price in prices):
        raise ValueError(f'{symbol}_scenario_invalid')
    market = closes[symbol][market_day]
    try:
        required_growth = implied_growth(fcf,market,rate)
    except ValueError:
        required_growth = None
    earnings = [r for r in rows if r.get('eps') is not None and isfinite(r['eps'])]
    earnings_coverage = sum(r['weight'] for r in earnings)
    return {
        'price':market, 'center':round(prices[1]), 'low':round(prices[0]), 'high':round(prices[2]),
        'cashflow_coverage':round(min(coverage,100),2), 'eps_coverage':round(min(earnings_coverage,100),2),
        'market_implied_growth':required_growth, 'base_cashflow_per_share':fcf,
        'discount':rate, 'growth_scenarios':growths, 'terminal_growth':TERMINAL_GROWTH,
        'manual_sources':[r['symbol'] for r in covered if r['symbol'] in MANUAL],
    }, rows


def compute(groups, source_facts, closes, as_of, market_day, *, observed_day):
    """Returns a report snapshot and the per-position evidence used to build it."""
    snapshot = {'as_of':as_of.isoformat(),'market_as_of':market_day.isoformat(),
                'scope':'REPORT_ONLY','model':'DCF_FCF_V1','price_source':'Nasdaq historical Close/Last',
                'symbols':{}}
    audit = {}
    for symbol in SYMBOLS:
        if symbol in OPTIONAL and symbol not in groups:
            continue
        try:
            snapshot['symbols'][symbol], audit[symbol] = value_group(
                symbol, groups[symbol], source_facts, closes, as_of, market_day, observed_day=observed_day)
        except (ValueError, KeyError) as exc:
            if symbol not in OPTIONAL:
                raise
            snapshot.setdefault('unavailable', {})[symbol] = str(exc)[:80]
    return snapshot, audit
