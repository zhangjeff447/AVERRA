"""Telegram details are rewritten in plain words and shortened; nothing unknown is dropped."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'research'), str(ROOT / 'engine/frozen')]
from plain import condense
from reporting import DETAIL_BREAK

FIX = Path(__file__).with_name('fixtures')


def details(text):
    return text.split(DETAIL_BREAK)[1].split('\n')


def test_real_report_is_short_and_plain():
    body = (FIX / 'report-2026-11-16-1230.txt').read_text()
    out = condense(body)
    lines = details(out)
    assert len(details(body)) == 58 and len(lines) <= 22
    assert out.split(DETAIL_BREAK)[0].replace('报价不可靠', '盘口待核实') == body.split(DETAIL_BREAK)[0]
    assert 'Agent C（预测市场）｜查了 4 个合约，都没有可靠报价（交易太少或报价过期），今天不作参考' in lines
    assert 'KiT｜一个月大概范围：SMH -15%~+22% · VOO -1%~+8%｜过去猜方向对 71%，和"一直猜涨"的 67% 差不多，只作参考' in lines
    assert '跨市场（5日涨跌，截至 11-13）｜美元 +1.1% · 黄金 -4.6% · VOO +2.6% · 原油 -2.5%' in lines
    assert '盘中（至 12:25）｜QQQ、SMH 都没有突破或跌破关键价位' in lines
    assert '利率｜政策利率 3.88% · 10年美债 5.10% · 2年美债 4.86% · 金融压力 -0.46（负数代表偏宽松）' in lines
    assert 'SMH 估值｜成分股 市盈率 31.4 · 盈利同比 +98% · 自由现金流收益率 2.6%｜官方数据不全，不判断贵贱' in lines
    assert lines[-1].startswith('说明｜只分析、不下单')
    for jargon in ('证据复核', '研究信号', '可比历史估值', '基金口径待核实', '前十大技术', 'STOP_NO_NEW_EVIDENCE'):
        assert jargon not in out


def test_verified_quote_is_kept_and_recap_is_plain():
    lines = details(condense((FIX / 'report-2026-11-12-1530.txt').read_text()))
    assert 'Agent C（预测市场）｜US imports Russian diesel by December 31?：市场认为成立的概率 9.5%' in lines
    assert 'Agent C（预测市场）｜另有 3 个合约报价不可靠，已略过' in lines
    recap = next(l for l in lines if l.startswith('预测市场今日｜'))
    assert '盘口待核实' not in recap and '报价不可靠' in recap


def test_unknown_lines_survive_and_other_messages_untouched():
    body = 'ETF 独立研究｜x' + DETAIL_BREAK + '某个新字段｜值\n研究信号｜WAIT'
    assert details(condense(body)) == ['某个新字段｜值']
    assert condense('ETF 独立研究｜历史纯文本') == 'ETF 独立研究｜历史纯文本'
    assert condense('守护者｜通知' + DETAIL_BREAK + 'x') == '守护者｜通知' + DETAIL_BREAK + 'x'


def test_independent_title_keeps_existing_plain_details():
    old=(FIX / 'report-2026-11-16-1230.txt').read_text()
    assert condense(old.removeprefix('ETF '))==condense(old).removeprefix('ETF ')
