"""Telegram-only plain-language version of the report details.

The stored report keeps every line; only the message sent to Telegram is shortened. Each known
line type is rewritten in everyday words or merged with its neighbours; internal bookkeeping
(coverage counters, model receipts, field inventories) is left out. A line this module does not
recognise is kept as it is, and any error returns the original text unchanged.

One-month drawdown odds (the fixed rule and the three-way debate about it) are not sent: R66 found
month-ahead drop odds no better than the long-run rate out of sample, and the user asked to leave
them out of Telegram (2026-12-07). They stay in the stored report.
"""
import re

from reporting import DETAIL_BREAK

TREND = {'↑': '向上', '↓': '向下', '→': '走平', '?': '待定'}
CROSS = {'美元 DXY': '美元', '黄金代理 GLD': '黄金', '标普500 VOO': 'VOO', 'WTI 原油期货': '原油'}
DROP = ('技术数据｜', '模型基准｜', '双源日线｜', '前十大技术｜', '公司及权重｜', '证据复核｜', '研究信号｜',
        '美元季度盈利预测样本｜', 'SMH 盈利预测覆盖｜', 'SMH 基金级远期市盈率｜', '新闻来源｜', 'moomoo 突发新闻｜',
        '观测日期｜', '估值日期：', '可比历史估值：', '基金口径待核实：', '缺项：', '成分股财务覆盖', 'TQQQ：估值参考',
        '宏观：', 'VOO 估值来源｜', 'VOO 情景估值 待核实', '估值｜快照待更新', '估值参考｜', '芯片销售数据｜',
        '增配依据｜', '长期优势｜', '报告范围｜', 'Polymarket 日内回顾', '新闻复核｜')
NUM = r'([+-]?\d+(?:\.\d+)?)'
MONTH = re.compile(r'^(回撤风险｜|三方辩论｜|(SMH|VOO) (偏低|正常|偏高|很高)｜近20日波动|(SMH|VOO)｜A .+ → 裁判 )')
MONTH_DETAILS = re.compile(r'^((SMH|VOO) (回撤规则|规则与辩论不一致|回撤裁决)｜|[AB] 追问 [CE]｜)')


def not_month(lines):
    return [l for l in lines if not MONTH.match(l)]


def pct(value, digits=0):
    return f'{float(value):+.{digits}f}%'


def condense(text):
    summary, divider, details = text.partition(DETAIL_BREAK)
    if not text.startswith(('ETF 独立研究','独立研究')):
        return text
    if not divider:
        return '\n'.join(not_month(text.split('\n')))
    try:
        lines = rewrite(details.split('\n'))
        summary = '\n'.join(voo_words(l) if l.startswith('VOO 官方估值｜') else
                            l if not l.startswith('Polymarket｜') else plain_words(l)
                            for l in not_month(summary.split('\n')))
    except Exception:            # never lose a report over formatting
        return text
    return summary + divider + '\n'.join(lines)


WORDS = (('盘口待核实', '报价不可靠'), ('成交不足，方向未确认', '交易太少'), ('成交待核实', '交易待核实'),
         ('无合格合约', '没有合适合约'), ('本轮暂无可用预测市场证据', '没有可用的预测市场'))


def voo_words(line):
    m = re.match(r'VOO 官方估值｜市盈率 ([\d.]+)× · 市净率 ([\d.]+)×（(\d{4})-(\d\d)-(\d\d)）$', line)
    if not m:
        return line
    return f'VOO 估值｜市盈率 {m[1]} 倍 · 市净率 {m[2]} 倍（Vanguard，{int(m[4])}/{int(m[5])} 数据）'


def plain_words(line):
    for old, new in WORDS:
        line = line.replace(old, new)
    return line


def find(lines, prefix):
    return next((l for l in lines if l.startswith(prefix)), None)


def rewrite(lines):
    out, used = [], set()

    def take(prefix):
        hits = [l for l in lines if l.startswith(prefix)]
        used.update(hits)
        return hits

    # Helm's overall conclusion basis first (research/helm_block.py, 2026-12-10).
    out.extend(take('Helm '))

    # Data date and baseline.
    data = find(lines, '技术数据｜'); base = find(lines, '模型基准｜')
    head = []
    if data:
        head.append(data.split('｜', 1)[1].replace(' 完整收盘', ' 收盘数据'))
    if base:
        head.append('定投基准：' + base.split('｜', 1)[1].replace('参考', ''))
    if head:
        out.append('数据｜' + ' · '.join(head))

    # The debate's outcome first.
    for l in take('裁决｜'):
        out.append('裁判｜' + l.split('｜', 1)[1])
    for l in take('原因｜'):
        out.append('复核没完成的原因｜' + l.split('｜', 1)[1])
    used.update(l for l in lines if MONTH_DETAILS.match(l))      # one-month drawdown rule and debate: not sent
    for l in take('波动依据｜'):                                 # the volatility facts themselves stay
        out.append('近期波动｜' + l.split('｜', 1)[1])

    # After-close market odds (R66), where the retired KiT outlook used to be.
    out.extend(take('VIX 对照｜') + take('涨跌方向｜') + take('概率依据｜'))

    # Agent C: keep only contracts with a verified quote; summarise the rest.
    c_lines = take('Agent C｜')
    good = [l for l in c_lines if '盘口是 ' in l]
    for l in good:
        parts = l.split('｜')
        body = parts[-1]
        label = body.split(' · ')[0]
        price = re.search(r'盘口是 ([\d.]+%)', body)
        out.append(f'Agent C（预测市场）｜{label}：市场认为成立的概率 {price[1]}' if price else 'Agent C（预测市场）｜' + body)
    bad = len(c_lines) - len(good)
    if bad and not good:
        out.append(f'Agent C（预测市场）｜查了 {bad} 个合约，都没有可靠报价（交易太少或报价过期），今天不作参考')
    elif bad:
        out.append(f'Agent C（预测市场）｜另有 {bad} 个合约报价不可靠，已略过')

    # News.
    review = find(lines, '新闻复核｜')
    views = dict(re.findall(r'(QQQ|SMH) (\S+)', review.split('｜', 1)[1])) if review else {}
    for fund in ('QQQ', 'SMH'):
        for l in take(fund + ' 新闻｜'):
            out.append(f'{fund} 新闻｜' + (views[fund] + '：' if fund in views else '') + l.split('｜', 1)[1])
    for l in take('新闻依据｜')[:3]:
        rest = l.split('｜', 1)[1]
        url = re.search(r'(https?://\S+)$', rest)
        words = rest[:url.start()].strip() if url else rest
        out.append('· ' + (words[:48] + '…' if len(words) > 48 else words) + (' ' + url[1] if url else ''))

    # Prices and markets.
    trend = find(lines, '中期均线｜')
    if trend:
        used.add(trend)
        out.append('中期趋势｜' + ' · '.join(f'{s} {TREND.get(a, a)}' for s, a in re.findall(r'(\w+)([↑↓→?])', trend)))
    intraday = find(lines, '盘中｜')
    levels = [l for l in lines if re.match(r'^(QQQ|SMH|TQQQ) 盘中至 \d\d:\d\d｜', l)]
    used.update(levels)
    if intraday:
        used.add(intraday)
        events = intraday.split('｜', 1)[1]
        until = re.search(r'盘中至 (\d\d:\d\d)', levels[0])[1] if levels else ''
        quiet = all('无确认事件' in part or '待确认' in part for part in events.split(' · '))
        out.append(f'盘中{"（至 " + until + "）" if until else ""}｜' +
                   ('QQQ、SMH 都没有突破或跌破关键价位' if quiet else events))
    if levels:
        bands = []
        for l in levels:
            m = re.match(r'^(\w+) 盘中至 [\d:]+｜支撑 \$([\d.]+) · 突破 \$([\d.]+)', l)
            if m:
                bands.append(f'{m[1]} ${float(m[2]):.0f}–${float(m[3]):.0f}')
        if bands:
            out.append('关键价位｜' + ' · '.join(bands) + '（跌破左边算转弱，升破右边算转强）')
    for l in take('跨市场｜'):
        items, day = [], ''
        for part in l.split('｜', 1)[1].split(' ／ '):
            m = re.match(r'^(.+?) \$?[\d.,]+(?:/桶)? · 1日 ' + NUM + '% · 5日 ' + NUM + r'%（(\d{4}-(\d\d-\d\d))）$', part)
            if m:
                items.append(f'{CROSS.get(m[1], m[1])} {pct(m[3], 1)}'); day = m[5]
            else:
                items.append(part.replace(' 待核实', ' 待核实'))
        out.append(f'跨市场（5日涨跌{"，截至 " + day if day else ""}）｜' + ' · '.join(items))
    for l in take('跨市场复核｜') + take('事件影响｜'):
        label, _, rest = l.partition('｜')
        fund, _, reason = rest.partition(' ')
        out.append(f'{fund} {"跨市场" if label == "跨市场复核" else "事件"}｜{reason.replace(" · ", "：", 1)}')
    rates = find(lines, '政策利率')
    fred = find(lines, '宏观补证｜')
    if rates or fred:
        used.update(x for x in (rates, fred) if x)
        bits = []
        for name, label in (('政策利率', '政策利率'), ('10年美债', '10年美债')):
            m = re.search(name + NUM + '%', rates or '')
            if m:
                bits.append(f'{label} {float(m[1]):.2f}%')
        m = re.search(r'2年美债 ' + NUM + '%', fred or '')
        if m:
            bits.append(f'2年美债 {float(m[1]):.2f}%')
        m = re.search(r'金融压力' + NUM, rates or '')
        if m:
            v = float(m[1])
            bits.append(f'金融压力 {v:+.2f}（{"负数代表偏宽松" if v < 0 else "正数代表偏紧"}）')
        if bits:
            out.append('利率｜' + ' · '.join(bits))

    # Fundamentals.
    semis = find(lines, '半导体：')
    sales = find(lines, '芯片销售数据｜')
    stock = next((l for l in lines if l.startswith('SMH 成分库存天数同比')), None)
    if semis or stock:
        used.update(x for x in (semis, sales, stock) if x)
        bits = []
        m = re.search(r'销售同比 ' + NUM + '%', semis or '')
        if m:
            month = re.search(r'｜(\d{4}-\d\d)', sales or '')
            bits.append(f'全球芯片销售同比 {pct(m[1], 1)}' + (f'（{month[1]} 数据）' if month else ''))
        m = re.search(r'同比 ' + NUM + '%', stock or '')
        if m:
            v = float(m[1])
            bits.append(f'SMH 成分公司库存天数同比 {pct(v, 1)}（{"库存在变多，留意" if v > 0 else "库存在变少"}）')
        if bits:
            out.append('半导体｜' + ' · '.join(bits))
    breadth = []
    for fund in ('QQQ', 'SMH'):
        l = find(lines, fund + ' 技术广度｜')
        if l:
            used.add(l)
            up = re.search(r'偏强 ([\d.]+)%/([\d.]+)%/([\d.]+)%', l)
            down = re.search(r'偏弱 ([\d.]+)%/([\d.]+)%/([\d.]+)%', l)
            if up and down:
                breadth.append(f'{fund} 走强 {float(up[3]):.0f}% · 走弱 {float(down[3]):.0f}%')
    if breadth:
        out.append('前十大持仓（周线，占基金权重）｜' + ' ／ '.join(breadth))
    for fund in ('QQQ', 'SMH', 'VOO'):
        sample = find(lines, fund + ' 成分样本｜')
        official = find(lines, fund + '估值：')
        scenario = next((l for l in lines if re.match(fund + r' 收盘 \$[\d.]+｜情景估值', l)), None)
        used.update(x for x in (sample, official, scenario) if x)
        bits = []
        if sample:
            for key, label, unit in (('滚动市盈率', '市盈率', ''), ('配对滚动EPS同比', '盈利同比', '%'),
                                     ('自由现金流收益率', '自由现金流收益率', '%')):
                m = re.search(key + ' ' + NUM + '[×%]', sample)
                if m:
                    v = float(m[1])
                    bits.append(f'{label} {pct(v) if label == "盈利同比" else (f"{v:.1f}" + unit)}')
        if scenario:
            m = re.search(r'收盘 \$([\d.]+)｜情景估值 \$(\d+)', scenario)
            r = re.search(r'情景区间 \$(\d+)–\$(\d+)', scenario)
            g = re.search(r'市场隐含增长 ([\d.]+%)', scenario)
            if m:
                bits.append(f'模型估值 ${m[2]}（现价 ${float(m[1]):.0f}' + (f'，区间 ${r[1]}–${r[2]}' if r else '') + '）')
            if g:
                bits.append(f'现价隐含每年增长 {g[1]}')
        fund_bits = []
        if official and not bits:
            for key, label in (('远期市盈率', '远期市盈率'), ('历史市盈率', '市盈率'), ('市净率', '市净率')):
                m = re.search(key + NUM, official)
                if m:
                    fund_bits.append(f'{label} {float(m[1]):.1f} 倍')
        if bits:
            out.append(f'{fund} 估值｜成分股 ' + ' · '.join(bits) + ('｜官方数据不全，不判断贵贱' if official else ''))
        elif fund_bits:
            out.append(f'{fund} 估值｜基金 ' + ' · '.join(fund_bits) + '｜成分股数据暂缺，不判断贵贱')
    out.extend(voo_words(l) for l in take('VOO 官方估值｜'))

    # Same-day prediction-market recap, appended by the service.
    recap = [l for l in lines if re.match(r'^\d\d:\d\d ET｜', l)]
    used.update(recap)
    if recap:
        out.append('预测市场今日｜' + ' · '.join(plain_words(l.replace(' ET｜', ' ')) for l in recap))

    # Anything not recognised stays, so nothing important disappears silently.
    out.extend(l for l in lines if l.strip() and l not in used and not l.startswith(DROP)
               and not re.match(r'^(QQQ|SMH) (前五家公司|技术广度|成分样本|新闻)｜', l)
               and not re.match(r'^(QQQ|SMH)(估值：|已发布市盈率)', l))
    if any(l.startswith(('增配依据｜', '长期优势｜', '报告范围｜')) for l in lines):
        out.append('说明｜只分析、不下单；要加仓得先证明比普通定投更好（至少 252 个交易日实测），目前还没有')
    return out
