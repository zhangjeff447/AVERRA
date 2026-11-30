"""Read saved Stock evidence without changing screening or holdings."""
from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
CLAIMS = ('SETUP_VALID', 'THESIS_SUPPORTED', 'DRAWDOWN_RISK_ELEVATED', 'EVENT_RISK_NEAR')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def read_seal(path):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > 1_000_000:
        raise ValueError('EVIDENCE_FILE_INVALID')
    record = json.loads(path.read_text())
    if digest(record['payload']) != record['sha256']:
        raise ValueError('EVIDENCE_SEAL_MISMATCH')
    return record['payload']


def seal(path, payload):
    import os
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w') as handle:
        json.dump(dict(payload=payload, sha256=digest(payload)), handle, ensure_ascii=False, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())


@contextmanager
def readonly(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        yield db


def saved_inputs(root, day):
    """Select by the frozen candidate rank, with ticker as deterministic tie break."""
    root = Path(root)
    report = json.loads((root/'data/shadow_daily'/day/'final.json').read_text())
    if report['trading_date'] != day or report['status'] != 'PIPELINE_COMPLETE':
        raise ValueError('CLOSE_REPORT_NOT_COMPLETE')
    cutoff = report['generated_at']
    archive = root/'data/shadow_daily'/day
    quant_run = json.loads((archive/'quant.json').read_text())['quant_run_id']
    fundamental_run = json.loads((archive/'fundamental.json').read_text())['fundamental_run_id']
    entries = {r['ticker']: r for r in report['entry_results']}
    with readonly(root/'data/shadow_daily_results.db') as db:
        rows = [dict(r) for r in db.execute('SELECT * FROM snapshots WHERE trading_date=? ORDER BY candidate_rank,ticker LIMIT 5', (day,))]
    output = []
    with readonly(root/'data/market_data.db') as quant, readonly(root/'data/fundamental_data.db') as fund, readonly(root/'data/research_data.db') as research:
        for row in rows:
            ticker = row['ticker']
            q = quant.execute('SELECT q.* FROM quant_scores q JOIN quant_runs r ON r.id=q.run_id WHERE r.asof=? AND q.run_id=? AND q.ticker=? AND julianday(r.scanned_at)<=julianday(?)', (day, quant_run, ticker, cutoff)).fetchone()
            f = fund.execute('SELECT f.* FROM fundamental_scores f JOIN fundamental_runs r ON r.id=f.run_id WHERE r.scan_date=? AND f.run_id=? AND f.ticker=? AND julianday(r.scanned_at)<=julianday(?)', (day, fundamental_run, ticker, cutoff)).fetchone()
            technical = dict(snapshot=row, entry=entries.get(ticker, {}))
            if q:
                technical.update(scores={k:q[k] for k in ('quant_score','momentum_score','relative_strength_score','technical_score','volume_score','risk_score')}, features=json.loads(q['features_json']))
            evidence = [dict(id='A:technical:'+ticker, role='A', facts=technical, as_of=day)]
            if f:
                full = json.loads(f['features_json'])
                fields = ('revenue_ttm','revenue_yoy','eps_yoy','net_income_ttm','operating_income_ttm',
                          'operating_cash_flow_ttm','free_cash_flow_ttm','cash','total_debt',
                          'assets','equity','gross_margin','operating_margin','current_ratio',
                          'fcf_yield','price_to_sales','dilution_yoy','roic')
                values = {k:full.get('values',{}).get(k) for k in fields}
                provenance = {k:[{name:r.get(name) for name in ('accession','accepted_at','start','end','unit')}
                                 for r in full.get('provenance',{}).get(k,[])[:2]] for k in fields}
                evidence.append(dict(id='B:sec:'+ticker, role='B', as_of=day,
                    facts=dict(values=values,provenance=provenance,full_features_sha256=digest(full),
                        confidence=f['confidence'], coverage_pct=f['coverage_pct'], source='SEC_EDGAR_COMPANYFACTS')))
            packet = research.execute('SELECT * FROM evidence_packets_v2 WHERE ticker=? AND julianday(created_at)<=julianday(?) ORDER BY created_at DESC LIMIT 1', (ticker, cutoff)).fetchone()
            if packet:
                p = json.loads(packet['packet_json'])
                events = []
                for group in ('recent_earnings', 'recent_material_events', 'other_events', 'guidance'):
                    for event in p.get(group, []):
                        if not isinstance(event, dict):
                            continue
                        official = [s for s in event.get('sources', []) if s.get('source_quality') in ('OFFICIAL_SEC','OFFICIAL_IR')]
                        if official and event.get('extraction_confidence') != 'LOW':
                            events.append(dict(event_type=event.get('event_type'), date=event.get('date'),
                                facts=event.get('verified_facts', [])[:3], sources=official[:2]))
                evidence.append(dict(id='B:verified:'+ticker, role='B', as_of=p.get('evidence_asof'),
                    facts=dict(coverage=p.get('coverage'), events=events[:8], scope='verified official events only')))
            tier = research.execute('SELECT * FROM tier_final_results WHERE ticker=? AND julianday(decided_at)<=julianday(?) ORDER BY decided_at DESC LIMIT 1', (ticker, cutoff)).fetchone()
            if tier:
                evidence.append(dict(id='B:tier:'+ticker, role='B', as_of=tier['decided_at'],
                    facts=dict(tier=dict(tier), interpretation='saved research assessment, not independent primary evidence')))
            output.append(dict(ticker=ticker, day=day, evidence=evidence))
    return output


def kit_evidence(path, day, tickers, now):
    try:
        payload = read_seal(path)
        stamp = datetime.fromisoformat(payload['sealed_at'])
        if (payload['schema'] != 'averra-stock-kit-risk/1' or payload['as_of'] != day
                or stamp.tzinfo is None or stamp > now):
            raise ValueError('KIT_DATE_OR_SCHEMA_INVALID')
        output = {}
        for ticker in tickers:
            row = payload['stocks'].get(ticker)
            if not row:
                continue
            keys = ('kit_vol_ratio','realized_ratio','q05_20d','drawdown_from_1y_high')
            if any(type(row.get(k)) not in (int,float) or not math.isfinite(row[k]) for k in keys):
                continue
            ratio = row['kit_vol_ratio']
            if ratio < 0 or row['realized_ratio'] < 0 or row['drawdown_from_1y_high'] > 0:
                continue
            if row['view'] not in ('ELEVATED','NORMAL','LOW'):
                continue
            output[ticker] = dict(id='D:kit:'+ticker, role='D', as_of=day,
                facts={k:row[k] for k in (*keys,'view')}, source_sha256=digest(payload),
                limitation='risk opinion only; direction uninformative; 15/20 independent dates')
        return output, None
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return {}, 'KIT_UNAVAILABLE:'+str(exc)[:100]


def evaluation_groups(path, accepted, asof, summarize):
    """Join matured saved outcomes to integrity-checked, prospective verdicts."""
    if not Path(path).exists():
        return dict(status='NO_DEBATE_HISTORY', horizons={})
    with readonly(path) as db:
        sealed = {(r['day'],r['ticker']):json.loads(r['payload']) for r in
                  db.execute('SELECT * FROM debate_results WHERE day<=?',(asof,))
                  if digest(json.loads(r['payload'])) == r['sha256']}
        verdicts = [dict(r) for r in db.execute('SELECT * FROM debate_verdicts WHERE trading_date<=?',(asof,))]
    lookup = {(r['trading_date'],r['ticker'],r['claim']):r for r in verdicts
              if (r['trading_date'],r['ticker']) in sealed
              and digest(sealed[(r['trading_date'],r['ticker'])]) == r['sha256']
              and sealed[(r['trading_date'],r['ticker'])]['recorded_at'][:10]<=asof}
    horizons = {}
    for horizon in (5,10,20):
        groups = {}
        for claim in CLAIMS:
            groups[claim] = {}
            for stance in ('SUPPORTED','REFUTED','UNRESOLVED'):
                rows = [r for r in accepted if r['horizon']==horizon and
                    lookup.get((r['trading_date'],r['ticker'],claim),{}).get('verdict')==stance]
                groups[claim][stance] = summarize(rows)
        horizons[str(horizon)] = groups
    return dict(status='DESCRIPTIVE_ONLY',horizons=horizons,
        interpretation='Compare twenty-session MAE across drawdown-risk cohorts; fewer than twenty independent scan dates cannot support a conclusion. Overlapping horizons remain dependent.')
