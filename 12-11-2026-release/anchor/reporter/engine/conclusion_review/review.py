"""Offline conclusion audit. JSON in, JSON out; no trading imports or writes."""
import argparse
import hashlib
import json
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def review(bundle):
    analysts = bundle['analysts']
    if len(analysts) != 2 or {a['role'] for a in analysts} != {'A', 'B'}:
        raise ValueError('exactly_A_and_B_required')
    for a in analysts:
        if a['seal_sha256'] != digest(a['payload']):
            raise ValueError('sealed_payload_changed')
    evidence = bundle['evidence']
    by_id = {e['id']: e for e in evidence}
    if len(by_id) != len(evidence):
        raise ValueError('duplicate_evidence_id')
    # Merge identical content OR a declared common upstream, transitively.
    groups = []
    for e in evidence:
        sha = e.get('content_sha256', '')
        if sha and (len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha)):
            raise ValueError('invalid_content_hash')
        keys = {('hash', sha)} if sha else set()
        if e.get('upstream_id'):
            keys.add(('upstream', e['upstream_id']))
        overlaps = [g for g in groups if keys & g['keys']]
        group = dict(ids={e['id']}, keys=keys)
        for g in overlaps:
            group['ids'].update(g['ids']); group['keys'].update(g['keys']); groups.remove(g)
        groups.append(group)
    claims = {}
    for a in analysts:
        seen = set()
        for c in a['payload']['claims']:
            if c['id'] in seen or c['assessment'] not in ('SUPPORT', 'REFUTE', 'UNKNOWN'):
                raise ValueError('invalid_claim')
            seen.add(c['id'])
            if any(i not in by_id for i in c['evidence_ids']):
                raise ValueError('unknown_evidence_reference')
            claims.setdefault(c['id'], {})[a['role']] = c
    previous = set(bundle.get('previous_content_sha256', []))
    rows = []
    for claim_id, pair in sorted(claims.items()):
        ids = {i for c in pair.values() for i in c['evidence_ids']}
        complete = all(by_id[i].get('content_sha256') and by_id[i].get('upstream_id') and by_id[i].get('source_url') and by_id[i].get('as_of') and by_id[i].get('methodology') for i in ids)
        relevant = [g for g in groups if g['ids'] & ids]
        new = sorted({by_id[i]['content_sha256'] for i in ids if by_id[i].get('content_sha256') and by_id[i]['content_sha256'] not in previous})
        role_groups = {role: {i for i, group in enumerate(groups) if group['ids'] & set(claim['evidence_ids'])} for role, claim in pair.items()}
        shared = len(pair) == 2 and bool(role_groups['A'] & role_groups['B'])
        assessments = {c['assessment'] for c in pair.values()}
        if len(pair) < 2 or any(not c['evidence_ids'] for c in pair.values()) or not ids or not complete or 'UNKNOWN' in assessments:
            status = 'INSUFFICIENT_EVIDENCE'
        elif len(assessments) > 1:
            status = 'UNRESOLVED_DISAGREEMENT'
        elif shared or len(relevant) < 2:
            status = 'AGREEMENT_WITH_SHARED_EVIDENCE'
        else:
            status = 'AGREEMENT_REQUIRES_INDEPENDENT_VERIFICATION'
        rows.append(dict(claim_id=claim_id, status=status, assessments={k:v['assessment'] for k,v in pair.items()},
                         declared_source_groups=len(relevant), shared_source_groups=shared, new_content_hashes=new,
                         next_step='Obtain new independently sourced evidence or a reproducible counterexample; retain unresolved claims.' if status != 'AGREEMENT_REQUIRES_INDEPENDENT_VERIFICATION' else 'Independently verify source accuracy, method and scope before accepting this claim.',
                         limitations=[c.get('limitations', []) for c in pair.values()]))
    return dict(schema_version=1, mode='OFFLINE_REVIEW_ONLY', input_sha256=digest(bundle),
                independence='DECLARED_PROVENANCE_ONLY_NOT_PROVEN',
                seal_scope='Payload integrity only; does not prove independent execution or original sealing time.',
                source_groups=[sorted(g['ids']) for g in groups], claims=rows,
                new_material_present=bool(previous) and any(r['new_content_hashes'] for r in rows),
                progress_scope='A changed content hash is new material only, not an independent source or validation progress.',
                trading_effect='NONE; output is not consumed by either trading engine',
                acceptance='No automatic truth, confidence uplift, performance approval or deployment approval.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='Explicit sanitized offline review JSON; never credentials or account databases')
    args = parser.parse_args()
    print(json.dumps(review(json.loads(args.input.read_text())), ensure_ascii=False, indent=2, allow_nan=False))
