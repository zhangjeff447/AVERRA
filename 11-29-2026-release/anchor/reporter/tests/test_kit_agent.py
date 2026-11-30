from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'research'),str(ROOT/'engine/frozen')]
from debate import CLAIMS, run
from ledger import read_seal, seal
from reporting import DETAIL_BREAK, message
from research import kit_agent

SESSION='2026-11-13'
CUTOFF='2026-11-16T10:00:00-05:00'


def view(m=.045,p=.69):
    return dict(median_20d=m,q05_20d=m-.09,q95_20d=m+.07,p_up_20d=p,vol_20d=.46)


def payload(session=SESSION,sealed='2026-11-13T17:40:00-05:00',**over):
    body=dict(schema='KIT_AGENT_D_V1',as_of=session,sealed_at=sealed,horizon_sessions=20,
        model=dict(ckpt='step_market_284M.pt',ckpt_sha256='ab'*32,train_end='2026-01-01'),
        funds={f:dict(direct=view(),composite=view(.06,.7),coverage_pct=69.0 if f=='SMH' else 39.1,
                      holdings_up_share=.8,display=dict(label='略偏涨',calibrated_up=.57,smoothed_median=.05,
                      smoothed_n=5,range_lo=-.18,range_hi=.22)) for f in ('SMH','VOO')},
        scorecard=dict(oos_2026=dict(anchors=21,smh_dir_hit=.71,smh_up_base_rate=.67,smh_vs_voo_hit=.62,
                                     smh_vs_voo_base_rate=.62,band90_coverage=.66,vol_rank_edge=.118,
                                     worst_miss='2026-10-09 预测 +7.5%（上涨概率 94%），实际 -26.3%'),
                       live=dict(matured=0)))
    body.update(over)
    return body


def write(root,body,session=SESSION):
    seal(Path(root)/'state/kit'/f'{session}.json',body)


def pair():
    return dict(a={'date':SESSION},b={'date':SESSION},data_cutoff=CUTOFF)


def test_missing_wrong_session_late_tampered_and_out_of_range_give_no_records(tmp_path):
    assert kit_agent.evidence(tmp_path,pair())==([],'KIT_FORECAST_ABSENT')
    write(tmp_path/'a',payload(session='2026-11-12'))
    assert kit_agent.evidence(tmp_path/'a',pair())==([],'KIT_FORECAST_WRONG_SESSION')
    write(tmp_path/'b',payload(sealed='2026-11-16T10:30:00-05:00'))
    assert kit_agent.evidence(tmp_path/'b',pair())==([],'KIT_FORECAST_AFTER_CUTOFF')
    write(tmp_path/'c',payload(sealed='2026-11-13T17:40:00'))           # naive time is rejected
    assert kit_agent.evidence(tmp_path/'c',pair())==([],'KIT_FORECAST_AFTER_CUTOFF')
    bad=payload(); bad['funds']['SMH']['direct']['p_up_20d']=1.4
    write(tmp_path/'d',bad)
    assert kit_agent.evidence(tmp_path/'d',pair())==([],'KIT_FORECAST_INVALID')
    write(tmp_path/'e',payload())
    path=tmp_path/'e/state/kit'/f'{SESSION}.json'
    env=json.loads(path.read_text()); env['payload']['funds']['SMH']['direct']['median_20d']=.5
    path.chmod(0o600); path.write_text(json.dumps(env))
    assert kit_agent.evidence(tmp_path/'e',pair())==([],'KIT_FORECAST_INVALID')


def test_bad_display_block_rejects_the_seal(tmp_path):
    bad=payload(); bad['funds']['VOO']['display']['label']='买入'
    write(tmp_path,bad)
    assert kit_agent.evidence(tmp_path,pair())==([],'KIT_FORECAST_INVALID')


def test_seal_without_display_still_renders(tmp_path):
    old=payload()
    for f in old['funds'].values(): f.pop('display')
    write(tmp_path,old)
    rows,status=kit_agent.evidence(tmp_path,pair())
    from reporting import report_lines
    summary,detail=report_lines([dict(r['facts'],fund=r['scope'][0]) for r in rows])
    assert status=='READY' and summary.startswith('KiT 一个月展望｜SMH 中间情景 +4.5%')


def test_valid_seal_gives_two_opinion_records_with_scorecard(tmp_path):
    write(tmp_path,payload())
    rows,status=kit_agent.evidence(tmp_path,pair())
    assert status=='READY' and [r['id'] for r in rows]==['model:D:kit:SMH','model:D:kit:VOO']
    for r in rows:
        assert r['role']=='D' and r['kind']=='model_forecast' and r['as_of']==SESSION
        assert r['facts']['use']=='OPINION_ONLY_NOT_PRICE_EVIDENCE_NOT_TRADING_AUTHORITY'
        assert r['facts']['scorecard']['oos_2026']['band90_coverage']==.66
    assert rows[0]['origin_id']==rows[1]['origin_id'] and rows[0]['raw_sha256']==rows[1]['raw_sha256']


def test_both_debaters_see_agent_d_from_round_zero_and_report_shows_it(tmp_path):
    folder=ROOT/'engine/state/analysis/2026-11-09/15-30'
    p=json.loads((folder/'sealed-pair.json').read_text())
    review=json.loads((folder/'conclusion-review.json').read_text())
    write(tmp_path,payload(session=p['a']['date'],sealed='2026-11-01T00:00:00+00:00'),session=p['a']['date'])
    d,status=kit_agent.evidence(tmp_path,p)
    assert status=='READY'
    seen=[]
    def model(role,phase,context,schema,deadline):
        ids={row['id'] for row in context['evidence']}
        if role=='JUDGE':
            assert 'must not settle any claim on Agent D alone' in context['model_forecast_guidance']
            return dict(findings=[dict(claim_id=c,verdict='UNRESOLVED',favored_role='NEITHER',evidence_ids=[],
                reason='fixture',remaining_uncertainty='fixture') for c in CLAIMS],summary='fixture')
        assert {'model:D:kit:SMH','model:D:kit:VOO'}<=ids
        assert 'state in your summary whether Agent D changes your view' in context['model_forecast_guidance']
        row=next(r for r in context['evidence'] if r['id']=='model:D:kit:SMH')
        assert set(row)=={'id','kind','scope','as_of','facts'}                 # compact prompt form
        seen.append((role,phase))
        return dict(role=role,phase=phase,claims=[dict(id=c,stance='UNRESOLVED',evidence_ids=[],reason='fixture')
            for c in CLAIMS],requests=[],summary='fixture',revisions=[dict(claim_id=c,previous_stance='UNRESOLVED',
            new_stance='UNRESOLVED',evidence_ids=[],reason='fixture') for c in CLAIMS] if phase=='revise' else [])
    result=run(p,tmp_path/'debate',model,day='2026-11-10',max_rounds=1,d_evidence=d,d_status=status)
    assert sorted(seen)==[('A','initial'),('A','revise'),('B','initial'),('B','revise')]
    assert read_seal(tmp_path/'debate/d-evidence.json')['payload']==d
    assert read_seal(tmp_path/'debate/input-seal.json')['payload']['d_evidence_sha256']
    assert result['automatic_trading'] is False and result['model_forecast_status']=='READY'
    body=message('2026-11-10','12:30',p,review,result)
    summary,details=body.split(DETAIL_BREAK)
    assert 'KiT 一个月展望｜SMH 略偏涨 · VOO 略偏涨 · 参考价值低' in summary
    assert 'KiT 详情｜SMH 中间 +5.0%，大概范围 -18%~+22%，同类判断历史上涨率 57%' in details
    assert '样本外方向命中 71%，一直猜涨 67%｜5日平滑 · 仅供辩论，不下单' in details
    from sender import review_blocks
    blocks=review_blocks(body)
    assert blocks is None or any(b.get('text','').startswith('KiT 一个月展望') for b in blocks if b['type']=='paragraph')


def test_without_agent_d_nothing_changes(tmp_path):
    folder=ROOT/'engine/state/analysis/2026-11-09/15-30'
    p=json.loads((folder/'sealed-pair.json').read_text())
    review=json.loads((folder/'conclusion-review.json').read_text())
    def model(role,phase,context,schema,deadline):
        assert 'model_forecast_guidance' not in context
        if role=='JUDGE':
            return dict(findings=[dict(claim_id=c,verdict='UNRESOLVED',favored_role='NEITHER',evidence_ids=[],
                reason='fixture',remaining_uncertainty='fixture') for c in CLAIMS],summary='fixture')
        return dict(role=role,phase=phase,claims=[dict(id=c,stance='UNRESOLVED',evidence_ids=[],reason='fixture')
            for c in CLAIMS],requests=[],summary='fixture',revisions=[])
    result=run(p,tmp_path/'debate',model,day='2026-11-10',max_rounds=0)
    assert result['model_forecasts']==[] and not (tmp_path/'debate/d-evidence.json').exists()
    assert 'Agent D' not in message('2026-11-10','12:30',p,review,result)
