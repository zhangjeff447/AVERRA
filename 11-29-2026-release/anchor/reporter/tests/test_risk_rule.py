"""Fixed drawdown-risk rule and the VOO valuation line shown in every window."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'research'), str(ROOT / 'engine/frozen')]
from plain import condense
from reporting import DETAIL_BREAK, risk_lines, risk_rating, with_official, with_valuation

CARD = dict(oos_2026=dict(vol_rank_edge=0.118, band90_coverage=0.66))


def forecast(fund, realized, median, kit, kit_ratio):
    return dict(fund=fund, direct=dict(vol_20d=kit), scorecard=CARD,
                risk=dict(realized_vol_20d=realized, realized_vol_20d_median_1y=median,
                          kit_vol_ratio=kit_ratio, drawdown_from_1y_high=-0.063))


def test_bands_and_bad_inputs():
    r = lambda x: risk_rating('VOO', dict(realized_vol_20d=x, realized_vol_20d_median_1y=1.0))
    assert [r(x)[0] for x in (0.5, 0.8, 1.0, 1.25, 1.5, 1.6, 3.0)] == ['偏低', '正常', '正常', '偏高', '偏高', '很高', '很高']
    assert r(0) is None and r(float('nan')) is None and r(float('inf')) is None
    assert risk_rating('VOO', {}) is None and risk_rating('QQQ', dict(realized_vol_20d=1, realized_vol_20d_median_1y=1)) is None
    assert risk_rating('VOO', dict(realized_vol_20d=0.2, realized_vol_20d_median_1y=0)) is None


def test_rule_gives_an_answer_when_the_debate_is_unresolved():
    debate = dict(adjudication={'x': 1}, c_status='USABLE', witness_answers=[],
                  risk_debate=dict(SMH=dict(A='SUPPORTED', B='SUPPORTED', D='ELEVATED', judge='SUPPORTED', judge_reason='r'),
                                   VOO=dict(A='UNRESOLVED', B='UNRESOLVED', D='NORMAL', judge='UNRESOLVED',
                                            judge_reason='近期下跌与高实波未获模型确认', judge_note='模型预测波动属正常')),
                  model_forecasts=[forecast('SMH', 0.677, 0.356, 0.70, 1.97), forecast('VOO', 0.229, 0.1216, 0.138, 1.14)])
    summary, details = risk_lines(debate)
    assert summary[0] == '回撤风险｜未来一个月（固定规则，按历史数据）'
    assert summary[1] == 'SMH 很高｜近20日波动是常态的 1.90 倍 · 历史同类：一个月内平均最大回撤 -9.8%，跌超10% 的概率 42%'
    assert summary[2] == 'VOO 很高｜近20日波动是常态的 1.88 倍 · 历史同类：一个月内平均最大回撤 -5.9%，跌超5% 的概率 41%'
    assert summary[3:] == ['四方辩论｜未来一个月回撤风险', 'SMH｜A 偏高 · B 偏高 · C 有合约 · D 偏高 → 裁判 偏高',
                           'VOO｜A 待定 · B 待定 · C 有合约 · D 正常 → 裁判 待定']
    assert not any(l.startswith('SMH 规则与辩论不一致') for l in details)
    assert ('VOO 规则与辩论不一致｜以规则为准：很高；辩论 待定（KiT 预测未来波动不高，但实际波动已经很大；'
            'KiT 的 90% 区间历来只覆盖 66% 的结果，偏窄，容易低估风险）') in details
    assert 'VOO 回撤规则｜很高（波动倍数 <0.80 偏低 · 0.80–1.25 正常 · 1.25–1.60 偏高 · ≥1.60 很高）｜历史同类：一个月内平均最大回撤 -5.9% · 跌超5% 41% · 跌超10% 15%｜2016–2026 回测' in details
    body = 'ETF 独立研究｜x\n' + '\n'.join(summary) + DETAIL_BREAK + '\n'.join(details)
    lines = condense(body).split(DETAIL_BREAK)[1].split('\n')
    assert lines[0].startswith('VOO 回撤规则｜') is False and any(l.startswith('VOO 规则与辩论不一致｜') for l in lines)


def test_rule_without_debate_and_without_data():
    summary, details = risk_lines(dict(model_forecasts=[forecast('VOO', 0.10, 0.12, 0.1, 0.8)]))
    assert summary == ['回撤风险｜未来一个月（固定规则，按历史数据）',
                       'VOO 正常｜近20日波动是常态的 0.83 倍 · 历史同类：一个月内平均最大回撤 -3.0%，跌超5% 的概率 17%']
    assert risk_lines(dict(model_forecasts=[dict(fund='VOO', direct={}, risk=None)])) == ([], [])


LINE = 'VOO 官方估值｜市盈率 24.7× · 市净率 5.3×（2026-09-30）'


def test_voo_valuation_every_window_once_and_plain():
    body = 'ETF 独立研究｜x\n复核完成' + DETAIL_BREAK + '某字段｜值'
    once = with_official(body, LINE)
    assert once == 'ETF 独立研究｜x\n复核完成\n' + LINE + DETAIL_BREAK + '某字段｜值'
    assert with_official(once, LINE) == once and with_official(body, None) == body
    assert with_official('ETF 独立研究｜x\nWAIT · 分析失败', LINE) == 'ETF 独立研究｜x\nWAIT · 分析失败'
    final = with_valuation(once, ['估值｜快照待更新', LINE, 'VOO 情景估值 待核实'])
    assert final.split(DETAIL_BREAK)[0].count(LINE) == 1
    sent = condense(once).split(DETAIL_BREAK)[0]
    assert sent.endswith('VOO 估值｜市盈率 24.7 倍 · 市净率 5.3 倍（Vanguard，9/30 数据）')


def test_fund_pe_shown_when_constituent_sample_is_missing():
    body = ('ETF 独立研究｜x' + DETAIL_BREAK +
            'QQQ估值：部分可用（2/8）；远期市盈率24.44，市净率8.92\nSMH估值：部分可用（2/8）；历史市盈率27.56，市净率9.77')
    lines = condense(body).split(DETAIL_BREAK)[1].split('\n')
    assert 'QQQ 估值｜基金 远期市盈率 24.4 倍 · 市净率 8.9 倍｜成分股数据暂缺，不判断贵贱' in lines
    assert 'SMH 估值｜基金 市盈率 27.6 倍 · 市净率 9.8 倍｜成分股数据暂缺，不判断贵贱' in lines
