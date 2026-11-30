from pathlib import Path
import json

from reporting import DETAIL_BREAK, message, review_conclusions, review_rows

ROOT = Path(__file__).resolve().parents[1]


def test_research_preview_uses_one_visible_row_per_symbol():
    folder = ROOT/'engine/state/analysis/2026-11-09/15-30'
    pair, review = [json.loads((folder/(name+'.json')).read_bytes())
                    for name in ('sealed-pair','conclusion-review')]
    verdict = dict(summary='研究待观察',holdings_assessment=[
        dict(symbol='QQQ',reason='短线偏弱，盈利仍有支撑'),
        dict(symbol='SMH',reason='短线偏弱，月线仍有支撑')],
        findings=[
            dict(claim_id='TQQQ_PRICE_VALID',verdict='SUPPORTED',reason='11 月 6 日收盘 $52.25'),
            dict(claim_id='TQQQ_ENHANCED_BUY',verdict='UNRESOLVED',reason='证据不足')])
    body = message('2026-11-09','15:30',pair,review,dict(status='COMPLETED',adjudication=verdict))
    summary, divider, details = body.partition(DETAIL_BREAK)
    assert divider
    assert summary.splitlines()[-5:]==[
        *review_rows(review_conclusions(verdict)), 'Polymarket｜本轮暂无可用预测市场证据']
    assert 'TQQQ' not in body
    assert 'VOO｜收盘行情待核实 · 综合判断待确认' in summary
    assert '中期均线｜' in details and '中期均线｜' not in summary


def test_incomplete_research_keeps_format_and_marks_uncertainty():
    assert review_rows(review_conclusions(None))==[
        '标的｜复核结论','VOO｜收盘行情待核实 · 复核未完成','QQQ｜复核未完成，证据待确认。',
        'SMH｜复核未完成，证据待确认。']
