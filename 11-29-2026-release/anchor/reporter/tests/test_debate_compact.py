"""Shorter revision prompts and bounded retry of quick model-call failures (report-only debate)."""
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'research'))
import model
from debate import (ALWAYS_FULL, CLAIMS, INDEX_NOTE, PROMPT_SOFT_LIMIT, cited_ids, context_chars, fit_budget,
                    focus_evidence, run)
from test_abcd_debate import Client, fixture_pair, scripted


# ---------------- evidence focus ----------------

def rows():
    return [dict(id='initial:A:QQQ', kind='computed_technical_output', scope=['QQQ'], as_of='d', facts={'x': 'a' * 50}),
            dict(id='derived:B:QQQ', kind='b_report_only_derived', scope=['QQQ'], as_of='d', facts={'x': 'b' * 500}),
            dict(id='macro:B:FRED:DGS10', kind='macro_observations', scope=['QQQ'], as_of='d', facts={'x': 'c' * 500}),
            dict(id='retrieved:SMH_ISSUER', kind='issuer', scope=['SMH'], as_of='d', facts={'x': 'd' * 500})]


def test_focus_keeps_cited_new_and_analyst_outputs_in_full():
    out = focus_evidence(rows(), {'derived:B:QQQ', 'retrieved:SMH_ISSUER'})
    by = {r['id']: r for r in out}
    assert [r['id'] for r in out] == [r['id'] for r in rows()]          # every ID stays citable
    assert by['initial:A:QQQ'] == rows()[0]                             # analyst output always full
    assert by['derived:B:QQQ'] == rows()[1] and by['retrieved:SMH_ISSUER'] == rows()[3]
    assert by['macro:B:FRED:DGS10'] == dict(id='macro:B:FRED:DGS10', kind='macro_observations', scope=['QQQ'],
                                            as_of='d', indexed_only=True)


def test_cited_ids_reads_claims_and_revisions():
    outputs = dict(A=dict(claims=[dict(evidence_ids=['x'])], revisions=[dict(evidence_ids=['y'])]),
                   B=dict(claims=[dict(evidence_ids=['z'])], revisions=[]))
    assert cited_ids(outputs) == {'x', 'y', 'z'} and cited_ids({}) == set()


def test_budget_guard_is_noop_when_small_and_shrinks_when_large():
    small = dict(evidence=rows(), community_reference=['c'])
    assert fit_budget(small, set()) is small
    big = dict(evidence=rows() + [dict(id='derived:B:big', kind='k', scope=['QQQ'], as_of='d', facts='x' * (PROMPT_SOFT_LIMIT + 10))],
               community_reference=['y' * 5000], community_guidance='g')
    out = fit_budget(big, {'derived:B:QQQ'})
    assert context_chars(out) <= PROMPT_SOFT_LIMIT
    assert next(r for r in out['evidence'] if r['id'] == 'derived:B:big')['indexed_only']
    assert next(r for r in out['evidence'] if r['id'] == 'derived:B:QQQ') == rows()[1]
    assert out['evidence_note'] == INDEX_NOTE and 'community_reference' in out   # removed only if still too long
    assert big['community_reference'] == ['y' * 5000]                            # input untouched


# ---------------- revise context in a full debate ----------------

def test_revision_resends_only_cited_or_new_evidence_and_skips_community(tmp_path):
    p, _ = fixture_pair(); contexts = []
    community = [dict(id='community:E:1', role='E', kind='community_context', scope=['QQQ'], as_of='2026-11-09',
                      facts=dict(text='社区摘要'))]
    b_rows = [dict(id='derived:B:fixture', role='B', kind='b_report_only_derived', scope=['QQQ'], as_of='2026-11-09',
                   facts=dict(note='现金流覆盖 ' * 40)),
              dict(id='macro:B:FRED:fixture', role='B', kind='macro_observations', scope=['QQQ'], as_of='2026-11-09',
                   facts=dict(note='十年期收益率 ' * 40))]

    def plan(role, phase, ids):
        if role == 'B':
            return {'QQQ_VALUATION_COMPLETE': dict(evidence_ids=['derived:B:fixture'])}, []   # cited, stance unchanged
        return {}, []
    result = run(p, tmp_path / 'debate', scripted(contexts, plan), day='2026-11-10', max_rounds=1, client=Client(),
                 b_evidence=b_rows, e_evidence=community, e_status=dict(status='OK'))
    assert result['adjudication'] is not None
    initial = {r: c for r, ph, c in contexts if ph == 'initial'}
    revise = {r: c for r, ph, c in contexts if ph == 'revise'}
    for role in ('A', 'B'):
        assert 'community_reference' in initial[role] and 'community_reference' not in revise[role]
        by = {e['id']: e for e in revise[role]['evidence']}
        assert 'facts' in by['derived:B:fixture'] and not by['derived:B:fixture'].get('indexed_only')  # cited: full
        assert by['macro:B:FRED:fixture'] == dict(id='macro:B:FRED:fixture', kind='macro_observations', scope=['QQQ'],
                                                  as_of='2026-11-09', indexed_only=True)            # uncited: ID only
        assert all(e['id'].startswith(ALWAYS_FULL) or e['id'] == 'derived:B:fixture'
                   for e in by.values() if not e.get('indexed_only'))
        assert revise[role]['evidence_note'] == INDEX_NOTE
    judge = next(c for r, ph, c in contexts if r == 'JUDGE')
    assert not any(e.get('indexed_only') for e in judge['evidence'])          # judge unchanged when small


# ---------------- model call retry ----------------

class Proc:
    """Scripted Codex CLI: each item is (returncode, stdout, stderr)."""
    script = []
    started = []

    def __init__(self, command, **kw):
        self.command = command; self.pid = 4242; Proc.started.append(command)

    def communicate(self, prompt=None, timeout=None):
        code, out, err = Proc.script.pop(0)
        self.returncode = code
        if code == 0:
            Path(self.command[self.command.index('--output-last-message') + 1]).write_text('{"ok": true}')
        return out, err


def runner(tmp_path, retries=3):
    login = subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', '')
    with patch.object(model.subprocess, 'run', return_value=login):
        return model.CodexResearch(tmp_path, retries=retries, retry_after=lambda role, attempt: 0)


def test_quick_rate_limit_failure_is_retried_once_and_recorded(tmp_path):
    Proc.script = [(1, json.dumps(dict(type='error', message='429 Too Many Requests: rate limit')) + '\n', ''), (0, '', '')]
    Proc.started = []
    m = runner(tmp_path)
    with patch.object(model.subprocess, 'Popen', Proc):
        assert m('A', 'initial', {}, {}, time.time() + 120) == {'ok': True}
    assert [r['status'] for r in m.receipts] == ['FAILED', 'COMPLETED']
    assert m.receipts[0]['error_class'] == 'RATE_LIMIT' and m.receipts[0]['attempt'] == 0
    assert m.receipts[1]['attempt'] == 1 and m.calls == 1 and m.retries_left == 2


def test_login_failure_is_not_retried(tmp_path):
    Proc.script = [(1, '', 'Error: not logged in. Please run codex login')]
    m = runner(tmp_path)
    with patch.object(model.subprocess, 'Popen', Proc):
        try:
            m('B', 'initial', {}, {}, time.time() + 120); raise AssertionError('expected failure')
        except RuntimeError as error:
            assert str(error) == 'research_model_unavailable'
    assert len(m.receipts) == 1 and m.receipts[0]['error_class'] == 'AUTH'


def test_retry_budget_is_shared_and_bounded(tmp_path):
    Proc.script = [(1, '', 'stream disconnected before completion')] * 3
    m = runner(tmp_path, retries=2)
    with patch.object(model.subprocess, 'Popen', Proc):
        try:
            m('A', 'revise', {}, {}, time.time() + 120); raise AssertionError('expected failure')
        except RuntimeError as error:
            assert str(error) == 'research_model_unavailable'
    assert [r['error_class'] for r in m.receipts] == ['NETWORK'] * 3 and m.retries_left == 0


def test_no_retry_when_too_little_time_remains(tmp_path):
    Proc.script = [(1, '', 'HTTP 503 service unavailable')]
    m = runner(tmp_path)
    with patch.object(model.subprocess, 'Popen', Proc):
        try:
            m('JUDGE', 'adjudicate', {}, {}, time.time() + 10); raise AssertionError('expected failure')
        except RuntimeError:
            pass
    assert len(m.receipts) == 1 and m.retries_left == 3


def test_failure_detail_is_short_and_redacted():
    cls, detail = model.classify_failure('', 'request to https://chatgpt.com/backend-api/x failed: connect ECONNRESET token=abcdefghijklmnopqrstuvwxyz0123456789')
    assert cls == 'NETWORK' and 'https://' not in detail and 'abcdefghijklmnopqrstuvwxyz' not in detail and len(detail) <= 160
    assert model.classify_failure('', '')[0] == 'UNKNOWN'
