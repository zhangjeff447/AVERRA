"""A/B analysis + sealed evidence review. No order, paper or scheduling entrypoint."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
from datetime import datetime, timezone
from review import digest, review

SYMBOLS = ('SMH', 'QQQ', 'TQQQ')


def evidence_record(identity, record, upstream, url, as_of, methodology):
    return dict(id=identity, content_sha256=digest(record), upstream_id=upstream,
                source_url=url, as_of=as_of, methodology=methodology,
                hash_scope='Normalized input record, not independently verified publisher content')


def conclusions(a_input, b_input, pair):
    """Only consumes already completed A/B outputs. Never changes either output."""
    analysts = []
    evidence = []
    requests = []
    for role, data in [('A', a_input), ('B', b_input)]:
        output = pair[role.lower()]
        claims = []
        role_ids = []
        if role == 'A':
            for symbol in SYMBOLS:
                identity = 'A:prices:' + symbol
                evidence.append(evidence_record(identity, data['bars'][symbol], 'market-price:' + symbol,
                    'https://finance.yahoo.com/quote/' + symbol + '/history/', data['date'],
                    'Existing A completed-session technical calculations; provider label is inherited, not independently verified'))
                role_ids.append(identity)
        else:
            def collect(value, path):
                if isinstance(value, dict):
                    if 'value' in value and ('provider' in value or 'source_url' in value):
                        identity = 'B:' + path
                        url = value.get('source_url', '')
                        # Nasdaq and Yahoo price-derived volatility share an economic basis.
                        upstream = 'market-price:QQQ' if 'qqq_volatility' in path else url.split('?')[0]
                        evidence.append(evidence_record(identity, value, upstream, url,
                            value.get('as_of', ''), value.get('methodology', '')))
                        role_ids.append(identity)
                    else:
                        for key, item in sorted(value.items()):
                            collect(item, path + '.' + key)
                elif isinstance(value, list):
                    for i, item in enumerate(value):
                        collect(item, path + '.' + str(i))
            collect(data, 'input')
        for symbol in SYMBOLS:
            result = output['symbols'][symbol]
            vote = result['vote']
            ready = role == 'A' or result['complete']
            assessment = ('SUPPORT' if vote == 'BUY_MORE' else 'REFUTE' if vote == 'BUY_LESS' else 'UNKNOWN') if ready else 'UNKNOWN'
            underlying = 'QQQ' if symbol == 'TQQQ' else symbol
            ids = ['A:prices:' + symbol] if role == 'A' else [i for i in role_ids if
                i.startswith('B:input.macro.') or i.startswith('B:input.valuations.' + underlying + '.')
                or symbol == 'SMH' and i.startswith('B:input.semiconductor.')
                or symbol == 'TQQQ' and i.startswith('B:input.leverage.')]
            claims.append(dict(id='increase_allocation:' + symbol, assessment=assessment, evidence_ids=ids,
                limitations=['Research interpretation of the existing vote; never an order instruction.',
                             'Technical timing and valuation are different hypotheses; agreement does not prove efficacy.']))
            if role == 'B':
                for name in result['missing']:
                    requests.append(dict(role=role, symbol=symbol, field=name,
                        reason='Required B metric missing or inadmissible',
                        required_evidence='Dated underlying-fund/index evidence with comparable methodology, availability time and raw source receipt; do not infer from peer votes.'))
                if not result['macro_complete']:
                    requests.append(dict(role=role, symbol=symbol, field='macro',reason='Macro set incomplete'))
                if not result['sector_complete']:
                    requests.append(dict(role=role, symbol=symbol, field='semiconductor_cycle',reason='Sector evidence incomplete'))
        claims.append(dict(id='long_term_net_of_tax_DCA_outperformance', assessment='UNKNOWN', evidence_ids=[],
                           limitations=['Neither technical votes nor current valuation snapshots establish prospective risk-matched net-of-tax outperformance.']))
        payload = dict(role=role, source_output_sha256=digest(output), source_input_sha256=digest(data), claims=claims,
                       input_access='Own role input only in existing isolated analyst process; comparison runs only after both completion receipts.')
        analysts.append(dict(role=role, payload=payload, seal_sha256=digest(payload)))
    return dict(analysts=analysts, evidence=evidence), requests


def audit_pair(a_input, b_input, pair, previous=None, source_context=None):
    original = digest(pair)
    bundle, requests = conclusions(a_input, b_input, pair)
    if previous:
        if previous['report_sha256'] != digest(previous['report']):
            raise ValueError('previous_review_tampered')
        bundle['previous_content_sha256'] = previous['report']['evidence_content_hashes']
    result = review(bundle)
    previous_keys = set(previous['report']['evidence_keys']) if previous else set()
    keys = sorted({e['upstream_id'] + ':' + e['content_sha256'] for e in bundle['evidence']})
    changed = sorted(set(keys) - previous_keys) if previous else []
    if previous and not changed:
        round_status = 'STOP_NO_NEW_EVIDENCE'
    elif any(c['status'] == 'UNRESOLVED_DISAGREEMENT' for c in result['claims']):
        round_status = 'UNRESOLVED_DISAGREEMENT'
    else:
        round_status = 'EVIDENCE_INSUFFICIENT_NO_FORCED_CONSENSUS'
    previous_claims = {c['claim_id']: c for c in previous['report']['claims']} if previous else {}
    revisions = [dict(claim_id=c['claim_id'], previous_status=previous_claims.get(c['claim_id'], {}).get('status'),
                      current_status=c['status'], assessments=c['assessments'],
                      changed=previous_claims.get(c['claim_id'], {}).get('assessments') != c['assessments'],
                      reason='Review actual new evidence and completeness, never the peer vote count.') for c in result['claims']]
    request_groups = {}
    for request in requests:
        underlying = 'QQQ' if request['symbol'] == 'TQQQ' else request['symbol']
        key = ('GLOBAL' if request['field'] == 'macro' else underlying) + ':' + request['field']
        group = request_groups.setdefault(key, dict(evidence_key=key, field=request['field'], affected_symbols=[], reason=request['reason']))
        group['affected_symbols'].append(request['symbol'])
    result.update(unique_evidence_requests=list(request_groups.values()), revisions=revisions, round_status=round_status, source_pair_sha256=original,
        previous_report_sha256=previous['report_sha256'] if previous else None,
        evidence_content_hashes=sorted({e['content_sha256'] for e in bundle['evidence']}),
        evidence_keys=keys, added_evidence_keys=changed, evidence_requests=requests,
        source_completion_receipts=pair['completion_receipts'],
        scope='Real deterministic A technical and B macro/valuation programs; not two independent LLM research reviewers.',
        automatic_resolution=False, trading_decision_unchanged=(original == digest(pair)))
    from component_assessment import build
    result['components']=build(pair['b'],data=b_input,context=source_context,cutoff=b_input['cutoff'])
    assert result['trading_decision_unchanged']
    return dict(report=result, report_sha256=digest(result), bundle=bundle)


def write_new(path, value):
    with Path(path).open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
    Path(path).chmod(0o600)


def run(candidate, inputs, destination, previous=None):
    candidate = Path(candidate).resolve()
    destination = Path(destination).resolve()
    # Fresh output root prevents a new round overwriting its predecessor.
    if destination.exists():
        raise ValueError('review_destination_must_be_new')
    a, b = copy.deepcopy(inputs['a']), copy.deepcopy(inputs['b'])
    if a['date'] != b['date']:
        raise ValueError('analyst_reference_dates_differ')
    cutoff = datetime.fromisoformat(inputs['observed_cutoff'])
    if cutoff.tzinfo is None or cutoff > datetime.now(timezone.utc):
        raise ValueError('invalid_review_cutoff')
    if datetime.fromisoformat(b['cutoff']) > cutoff:
        raise ValueError('b_after_review_cutoff')
    sys.path[:0] = [str(candidate/'runtime'), str(candidate/'frozen')]
    from common import verify
    verify()
    from intraday_analysis import seal_pair
    from quality import admission
    source_date = b['date']
    b['date'] = inputs['b_source_date']
    b, rejected = admission(b, Path(inputs['b_raw_root'])/'raw')
    b['date'] = source_date
    destination.mkdir(parents=True, mode=0o700)
    # No feeds, quotes, account planners, simulations or trading entrypoints run.
    pair = seal_pair(a, b, destination/'analyst-state', inputs['slot_key'],
        observed_cutoff=inputs['observed_cutoff'], current_signal=inputs['current_signal'])
    write_new(destination/'sealed-pair.json', pair)
    write_new(destination/'b-admission.json', dict(rejections=rejected, admitted_input_sha256=digest(b)))
    result = audit_pair(a, b, pair, previous, inputs.get('source_context'))
    result['report']['b_admission_rejections'] = rejected
    result['report']['run_kind'] = inputs['run_kind']
    result['report']['input_snapshot_sha256'] = digest(inputs)
    result['report_sha256'] = digest(result['report'])
    write_new(destination/'conclusion-review.json', result)
    return result


def install_analysis_boundary(candidate, destination):
    """Command-line runs cannot network or write outside their new review root."""
    candidate = Path(candidate).resolve()
    destination = Path(destination).resolve()
    def audit(name, args):
        if name.startswith('socket.') or name in ('os.system', 'os.posix_spawn'):
            raise PermissionError('analysis_network_or_shell_denied')
        if name == 'open':
            path, mode, flags = args
            if isinstance(path, int): return
            writing = isinstance(mode, str) and any(c in mode for c in 'wax+') or isinstance(flags, int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC)
            if writing and not Path(path).resolve().is_relative_to(destination):
                raise PermissionError('analysis_external_write_denied')
        if name == 'sqlite3.connect' and args[0] != ':memory:':
            if not Path(args[0]).resolve().is_relative_to(destination):
                raise PermissionError('analysis_external_database_denied')
        if name in ('os.mkdir', 'os.remove', 'os.rmdir', 'os.rename'):
            paths = args[:2] if name == 'os.rename' else args[:1]
            if any(not Path(p).resolve().is_relative_to(destination) for p in paths):
                raise PermissionError('analysis_external_mutation_denied')
        if name == 'subprocess.Popen':
            argv = args[1]
            if (not isinstance(argv, list) or len(argv) != 5 or argv[0] != sys.executable
                    or argv[1] != '-B' or argv[2] != str(candidate/'runtime/worker.py')
                    or argv[3] not in ('A','B') or not Path(argv[4]).resolve().is_relative_to(destination)):
                raise PermissionError('analysis_unexpected_process_denied')
    sys.addaudithook(audit)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous', type=Path)
    args = parser.parse_args()
    inputs = json.loads(args.input.read_text())
    previous = json.loads(args.previous.read_text()) if args.previous else None
    install_analysis_boundary(args.candidate, args.output)
    result = run(args.candidate, inputs, args.output, previous)
    print(json.dumps(dict(status=result['report']['round_status'], output=str(args.output),
        gaps=len(result['report']['evidence_requests']), trading_decision_unchanged=result['report']['trading_decision_unchanged']), ensure_ascii=False))
