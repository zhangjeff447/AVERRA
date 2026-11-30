"""A/B/C/D debate: drawdown-risk claims, C and D as witnesses, compact prompts, four-way report lines."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'research'), str(ROOT / 'engine/frozen')]
import debate as D
from debate import CLAIMS, RISK, adjudicate, model_evidence, run
from ledger import read_seal, seal
from reporting import DETAIL_BREAK, message, risk_lines
from research import kit_agent
from test_kit_agent import payload

FOLDER = ROOT / 'engine/state/analysis/2026-11-09/15-30'


def fixture_pair():
    return json.loads((FOLDER / 'sealed-pair.json').read_text()), json.loads((FOLDER / 'conclusion-review.json').read_text())


def d_records(tmp_path, p, *, risk=True):
    body = payload(session=p['a']['date'], sealed='2026-11-01T00:00:00+00:00')
    body['holdings'] = {s: dict(median_20d=.01 * i, q05_20d=-.1 - .01 * i, q95_20d=.2, p_up_20d=.5, vol_20d=.3 + .02 * i)
                        for i, s in enumerate(('NVDA', 'TSM', 'AVGO', 'AAPL', 'MSFT'))}
    body['funds']['SMH']['weights'] = {'NVDA': 20.2, 'TSM': 9.6, 'AVGO': 5.6}
    body['funds']['VOO']['weights'] = {'NVDA': 8.2, 'AAPL': 6.7, 'MSFT': 5.5}
    if risk:
        body['funds']['SMH']['risk'] = dict(realized_vol_20d=.44, realized_vol_20d_median_1y=.33, drawdown_from_1y_high=-.12, sessions=273)
        body['funds']['VOO']['risk'] = dict(realized_vol_20d=.14, realized_vol_20d_median_1y=.80, drawdown_from_1y_high=-.03, sessions=273)
    seal(Path(tmp_path) / 'state/kit' / f"{p['a']['date']}.json", body)
    rows, status = kit_agent.evidence(tmp_path, p)
    assert status == 'READY'
    return rows


C_COVERAGE = [dict(id='coverage:C:theme:semis', role='C', kind='prediction_market_coverage', scope=['SMH'],
                   origin_id='polymarket:x', as_of='2026-11-10', raw_sha256='c' * 64,
                   facts=dict(label='半导体出口', category='半导体', status='NO_MATCHING_CONTRACT', notice='NONE')),
              dict(id='coverage:C:theme:macro', role='C', kind='prediction_market_coverage', scope=['QQQ'],
                   origin_id='polymarket:y', as_of='2026-11-10', raw_sha256='d' * 64,
                   facts=dict(label='联储', category='宏观经济', status='QUALITY_UNVERIFIED', contracts_checked=3,
                              quality_reasons=['SPREAD_TOO_WIDE'], notice='NONE'))]


class Client:
    timeout = 6; requests = 0
    def __init__(self): self.failures = []; self.calls = []
    def retrieve(self, source_id, **kw):
        self.calls.append(source_id); return None


def scripted(contexts, plan):
    """Fake model: plan(role, phase, ids) -> (claims overrides, requests, revision overrides)."""
    def model(role, phase, context, schema, deadline):
        contexts.append((role, phase, context))
        if role == 'JUDGE':
            return dict(findings=[dict(claim_id=c, verdict='UNRESOLVED', favored_role='NEITHER', evidence_ids=[],
                                       reason='fixture', remaining_uncertainty='fixture') for c in CLAIMS], summary='fixture')
        ids = {r['id'] for r in context['evidence']}
        over, requests = plan(role, phase, ids)
        claims = [dict(id=c, stance='UNRESOLVED', evidence_ids=[], reason='fixture') for c in CLAIMS]
        for c in claims:
            c.update(over.get(c['id'], {}))
        out = dict(role=role, phase=phase, claims=claims, requests=requests, summary='fixture', revisions=[])
        if phase == 'revise':
            out['revisions'] = [dict(claim_id=c['id'], previous_stance='UNRESOLVED', new_stance=c['stance'],
                                     evidence_ids=c['evidence_ids'], reason='fixture') for c in claims]
        return out
    return model


def test_claims_schema_and_prompt_agree():
    schema = json.loads((ROOT / 'research/agent_schema.json').read_text())
    assert len(CLAIMS) == 11 and RISK <= set(CLAIMS)
    assert schema['properties']['claims']['minItems'] == schema['properties']['claims']['maxItems'] == len(CLAIMS)
    assert 'Exactly ELEVEN claims' in (ROOT / 'research/model.py').read_text()


def test_risk_block_and_holdings_detail(tmp_path):
    p, _ = fixture_pair()
    smh, voo = d_records(tmp_path, p)
    assert smh['facts']['risk']['view'] == 'ELEVATED' and smh['facts']['risk']['kit_vol_ratio'] == round(.46 / .33, 3)
    assert voo['facts']['risk']['view'] == 'LOW'
    assert [h['symbol'] for h in smh['detail']['holdings']] == ['AVGO', 'TSM', 'NVDA']          # by vol, SMH only
    assert {h['symbol'] for h in voo['detail']['holdings']} == {'NVDA', 'AAPL', 'MSFT'}
    old = d_records(tmp_path / 'old', p, risk=False)
    assert 'risk' not in old[0]['facts']


def test_prompt_drops_urls_hashes_detail_and_compacts_agent_d(tmp_path):
    p, _ = fixture_pair()
    rows = d_records(tmp_path, p)
    extra = dict(id='news:B:x', role='B', kind='dated_news_context', scope=['SMH'], source_url='https://example.com/a',
                 origin_assurance='boilerplate', raw_sha256='e' * 64, as_of='2026-11-09', facts=dict(value=1.23456789))
    out = model_evidence([*rows, extra])
    assert all('source_url' not in r and 'origin_assurance' not in r and 'detail' not in r for r in out)
    assert out[2]['facts']['value'] == 1.235
    facts = out[0]['facts']
    assert set(facts) == {'horizon_sessions', 'direct', 'top10_composite', 'risk', 'scorecard', 'label'}
    assert facts['scorecard'] == dict(direction_hit=.71, always_up=.67, band90_coverage=.66, vol_rank_edge=.118, live_matured=0)


def test_debaters_question_agent_d_and_both_see_the_answer(tmp_path):
    p, review = fixture_pair()
    rows = d_records(tmp_path, p)
    contexts = []

    def plan(role, phase, ids):
        if phase == 'initial':
            assert 'AGENT_D' in next(c for r, ph, c in contexts if r == role and ph == phase)['sources']
            return {}, [dict(claim_id='SMH_DRAWDOWN_RISK_ELEVATED', source_id='AGENT_D', question='哪几只持仓回撤风险最大？')]
        assert 'answer:D:SMH' in ids
        return {}, []
    client = Client()
    result = run(p, tmp_path / 'debate', scripted(contexts, plan), day='2026-11-10', max_rounds=2, client=client,
                 d_evidence=rows, d_status='READY')
    assert client.calls == []                                     # witnesses never touch the network budget
    assert [a['requested_by'] for a in result['witness_answers']] == ['A', 'B'] and all(a['answered'] for a in result['witness_answers'])
    answer = read_seal(tmp_path / 'debate/answers/answer-D-SMH.json')['payload']
    assert answer['role'] == 'D' and answer['facts']['riskiest_holdings'][0]['symbol'] == 'AVGO'
    assert result['risk_debate']['SMH']['D'] == 'ELEVATED' and result['risk_debate']['VOO']['D'] == 'LOW'
    assert result['status'] == 'STOP_NO_NEW_EVIDENCE' and result['rounds'] == 2
    judge = next(c for r, ph, c in contexts if r == 'JUDGE')
    assert 'never from D alone' in judge['model_forecast_guidance']
    body = message('2026-11-10', '12:30', p, review, result)
    summary, details = body.split(DETAIL_BREAK)
    assert '四方辩论｜未来一个月回撤风险' in summary
    assert 'SMH｜A 待定 · B 待定 · C 未参与 · D 偏高 → 裁判 待定' in summary
    assert 'A 追问 D｜哪几只持仓回撤风险最大？（已作答）' in details
    assert 'D 风险依据｜SMH 近20日实际波动 44%（常态 33% 的 1.33 倍） · KiT 预测未来20日 46%（1.39 倍）' in details
    facts = answer['facts']
    assert facts['view'] == 'ELEVATED' and '>=1.25 ELEVATED' in facts['rule'] and facts['realized_ratio'] == round(.44 / .33, 3)
    assert facts['band90_coverage'] == .66 and 'looks ahead' in facts['note']


def test_answer_counts_as_new_material_only_for_risk_claims(tmp_path):
    p, _ = fixture_pair()
    rows = d_records(tmp_path, p)

    def plan(claim):
        def inner(role, phase, ids):
            if phase == 'initial':
                return {}, [dict(claim_id=claim, source_id='AGENT_D', question='q')] if role == 'A' else []
            if role == 'A':
                return {claim: dict(stance='SUPPORTED', evidence_ids=['answer:D:SMH', 'model:D:kit:SMH'], reason='KiT')}, []
            return {}, []
        return inner
    ok = run(p, tmp_path / 'ok', scripted([], plan('SMH_DRAWDOWN_RISK_ELEVATED')), day='2026-11-10', max_rounds=1,
             client=Client(), d_evidence=rows, d_status='READY')
    assert ok['adjudication'] is not None and ok['risk_debate']['SMH']['A'] == 'SUPPORTED'
    bad = run(p, tmp_path / 'bad', scripted([], plan('SMH_ENHANCED_BUY')), day='2026-11-10', max_rounds=1,
              client=Client(), d_evidence=rows, d_status='READY')
    assert bad['status'] == 'DEBATE_INCOMPLETE' and bad['error_code'] == 'confident_revision_without_new_source'


def test_judge_cannot_settle_risk_on_agent_d_alone(tmp_path):
    p, _ = fixture_pair()
    rows = d_records(tmp_path, p)
    evidence = {r['id']: r for r in rows}
    evidence['cross:B:VOO'] = dict(id='cross:B:VOO', role='B', kind='cross_market_quote', scope=['VOO'], facts={})
    base = [dict(claim_id=c, verdict='UNRESOLVED', favored_role='NEITHER', evidence_ids=[], reason='r', remaining_uncertainty='u')
            for c in CLAIMS if c not in RISK]
    judged = adjudicate(dict(findings=base + [
        dict(claim_id='SMH_DRAWDOWN_RISK_ELEVATED', verdict='SUPPORTED', favored_role='A', evidence_ids=['model:D:kit:SMH'], reason='r', remaining_uncertainty=''),
        dict(claim_id='VOO_DRAWDOWN_RISK_ELEVATED', verdict='REFUTED', favored_role='B', evidence_ids=['model:D:kit:VOO', 'cross:B:VOO'], reason='r', remaining_uncertainty='')],
        summary='s'), evidence)
    f = {x['claim_id']: x for x in judged['findings']}
    assert f['SMH_DRAWDOWN_RISK_ELEVATED']['verdict'] == 'UNRESOLVED' and 'KiT' in f['SMH_DRAWDOWN_RISK_ELEVATED']['remaining_uncertainty']
    assert f['VOO_DRAWDOWN_RISK_ELEVATED']['verdict'] == 'REFUTED'
    wrong = adjudicate(dict(findings=base + [
        dict(claim_id='SMH_DRAWDOWN_RISK_ELEVATED', verdict='SUPPORTED', favored_role='A', evidence_ids=['cross:B:VOO'], reason='r', remaining_uncertainty=''),
        dict(claim_id='VOO_DRAWDOWN_RISK_ELEVATED', verdict='UNRESOLVED', favored_role='NEITHER', evidence_ids=[], reason='r', remaining_uncertainty='')],
        summary='s'), evidence)
    assert next(x for x in wrong['findings'] if x['claim_id'] == 'SMH_DRAWDOWN_RISK_ELEVATED')['verdict'] == 'UNRESOLVED'   # VOO-only evidence


def test_silent_agent_c_is_named_and_can_be_questioned(tmp_path):
    p, _ = fixture_pair()
    contexts = []

    def plan(role, phase, ids):
        if phase == 'initial' and role == 'B':
            return {}, [dict(claim_id='SMH_DRAWDOWN_RISK_ELEVATED', source_id='AGENT_C', question='有没有出口管制合约？')]
        if phase == 'revise':
            assert 'answer:C:themes' in ids
        return {}, []
    result = run(p, tmp_path / 'debate', scripted(contexts, plan), day='2026-11-10', max_rounds=1, client=Client(),
                 c_evidence=C_COVERAGE)
    first = next(c for r, ph, c in contexts if r == 'A' and ph == 'initial')
    assert 'none passed quality checks today' in first['prediction_guidance'] and 'AGENT_C' in first['sources']
    assert 'AGENT_D' not in first['sources'] and result['c_status'] == 'NO_QUALIFIED_CONTRACT'
    answer = read_seal(tmp_path / 'debate/answers/answer-C-themes.json')['payload']
    assert [t['status'] for t in answer['facts']['themes']] == ['NO_MATCHING_CONTRACT', 'QUALITY_UNVERIFIED']
    summary, _ = risk_lines(result)
    assert summary[1] == 'SMH｜A 待定 · B 待定 · C 无合格合约 · D 无数据 → 裁判 待定'


def test_incomplete_debate_still_shows_agent_d_view():
    summary, details = risk_lines(dict(adjudication=None, c_status='ABSENT',
                                       risk_debate=dict(SMH=dict(D='ELEVATED'), VOO=dict(D='NORMAL')), model_forecasts=[]))
    assert summary == ['四方辩论｜未来一个月回撤风险（复核未完成）', 'SMH｜D 偏高 · 其余待复核', 'VOO｜D 正常 · 其余待复核']
    assert risk_lines(dict(adjudication=None)) == ([], [])


def test_judge_gets_its_own_longer_time_limit(tmp_path, monkeypatch):
    import model as M
    seen = {}

    class FakeProc:
        pid = 1; returncode = 0
        def __init__(self, cmd, cwd=None, **kw): self.cwd = Path(cwd)
        def communicate(self, prompt=None, timeout=None):
            seen[self.cwd.name.split('-')[1]] = timeout
            (self.cwd / 'answer.json').write_text('{}')
            return '', ''
    monkeypatch.setattr(M.subprocess, 'Popen', FakeProc)
    m = object.__new__(M.CodexResearch)
    import threading
    m.root = tmp_path; m.max_calls = 7; m.call_seconds = 45; m.judge_seconds = 70; m.executable = 'codex'
    m.calls = 0; m.receipts = []; m.lock = threading.Lock(); m.env = {}
    import time as _t
    for role in ('A', 'JUDGE'):
        try:
            m(role, 'x', {}, {'type': 'object'}, _t.time() + 200)
        except Exception:
            pass
    assert seen['A'] <= 45.01 and 69 < seen['JUDGE'] <= 70.01
    assert 'judge_seconds=70' in (ROOT / 'research/integration.py').read_text()
