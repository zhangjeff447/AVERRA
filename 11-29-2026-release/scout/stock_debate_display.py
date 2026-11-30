"""Plain Chinese Telegram display; no analysis or verdict changes."""
import html
import re

from stock_debate_data import CLAIMS

LABELS = dict(SUPPORTED='成立',REFUTED='不成立',UNRESOLVED='待定')
RISK = dict(SUPPORTED='偏高',REFUTED='不高',UNRESOLVED='待定')
EVENT = dict(SUPPORTED='有',REFUTED='没有',UNRESOLVED='没查到')
KIT = dict(ELEVATED='偏高',NORMAL='正常',LOW='偏低',UNAVAILABLE='无数据')
TOPICS = ('入场','基本面','回撤','事件')
KIT_SUMMARY = '判断回撤的准确度 0.51，只看历史波动是 0.41；已验证 15/20 天，未满 20 天只作参考'


def friendly_error(error, *, source=None):
    """Raw diagnostics remain in sealed records and the runtime log."""
    text = str(error).lower()
    if source=='C' or 'polymarket' in text or '预测市场' in text:
        return '预测市场今天数据读取失败，没有参考'
    if source=='D' or 'kit_' in text:
        return 'KiT 今天风险资料未完成，只参考其他已核实资料'
    if 'chatgpt_login' in text:
        return '研究账户需要重新登录，本轮未完成'
    if 'timeout' in text or 'budget' in text or 'deadline' in text:
        return '复核未在规定时间内完成'
    if 'evidence' in text or 'schema' in text or 'model_' in text:
        return '研究结果未通过核验，本轮暂不下结论'
    return '本轮资料复核未完成，结论暂待确认'


def short_text(value, fallback, limit):
    value = ' '.join(str(value or '').split())
    if not value or re.search(r'\w*Error:|[A-Z]+_[A-Z_]+',value):
        value = fallback
    return html.escape(value[:limit])


def verdict_label(claim, stance):
    return (RISK if claim==CLAIMS[2] else EVENT if claim==CLAIMS[3] else LABELS)[stance]


def plain_reason(row):
    if row.get('plain_reason'):
        return short_text(row['plain_reason'],'资料尚未核实',30)
    if row['claim']==CLAIMS[3] and row['stance']=='UNRESOLVED':
        return '没有核实到明确的未来事件日期'
    # Compatibility with older seals, without another model call or partial numbers.
    clauses=re.split('[，；。]',row['reason'])
    selected=''
    for clause in clauses:
        combined=selected+'，'+clause if selected else clause
        if len(combined)>30:
            break
        selected=combined
    return short_text(selected,'详情保留原有复核理由',30)


def render(day, results, errors=()):
    lines = [f'四方辩论｜{day} 前 5 名','只供参考，买卖建议以每日摘要为准','']
    details = []
    complete = [row for row in results if row['status']=='COMPLETE']
    for index,result in enumerate(results,1):
        ticker = html.escape(result['ticker'])
        if result['status']!='COMPLETE':
            lines.append(f'<b>{index}. {ticker}：复核尚未完成</b>')
            reason = friendly_error(result.get('reason',''))
            lines.extend([f'・现在能不能买：待定，{reason}',
                          '・基本面：待定，资料尚未核实',
                          '・回撤风险：待定，资料尚未核实',
                          '・未来两周的事件：没查到',''])
            details.append(ticker+'｜'+reason)
            continue
        judgment = result['judgment']
        claims = {row['claim']:row for row in judgment['claims']}
        fallback = '入场待确认，注意回撤' if claims[CLAIMS[0]]['stance']=='UNRESOLVED' else '结合风险谨慎参考'
        headline = short_text(judgment.get('plain_headline'),fallback,20)
        lines.append(f'<b>{index}. {ticker}：{headline}</b>')
        names = ('现在能不能买','基本面','回撤风险','未来两周的事件')
        for key,name in zip(CLAIMS,names):
            row = claims[key]
            stance = row['stance']
            reason = plain_reason(row)
            annotation = ''
            if key==CLAIMS[2]:
                view = result['d_view']
                agrees = ((stance=='SUPPORTED' and view=='ELEVATED') or
                          (stance=='REFUTED' and view in ('NORMAL','LOW')))
                if view!='UNAVAILABLE' and not agrees:
                    annotation = '（KiT：'+KIT[view]+'）'
            lines.append(f'・{name}：{verdict_label(key,stance)}，{reason}{annotation}')
        lines.append('')
        evidence_ids = sorted({key for role in ('A','B') for row in result['final'][role]['claims'] for key in row['evidence_ids']}
                              | {key for row in judgment['claims'] for key in row['evidence_ids']}
                              | {row['id'] for row in result.get('evidence',[]) if row['role'] in ('C','D')})
        aliases = {key:str(n) for n,key in enumerate(evidence_ids,1)}
        section = [ticker]
        for role in ('A','B'):
            opinions = {row['claim']:row for row in result['final'][role]['claims']}
            statements = [name+verdict_label(key,opinions[key]['stance']) for key,name in zip(CLAIMS,TOPICS)]
            citations = sorted({aliases[key] for row in opinions.values() for key in row['evidence_ids']},key=int)
            section.append(role+'｜'+'、'.join(statements)+'；证据 '+('/'.join(citations) or '无'))
        c_status = result.get('c_status')
        section.append('C｜'+('有通过质量核验的合约' if c_status=='AVAILABLE' else '今天没有可用合约'))
        contracts = [r for r in result.get('evidence',[]) if r['role']=='C']
        if contracts:
            facts=contracts[0]['facts']
            section.append('事件盘口｜'+html.escape(facts['question'][:55])+f' 是 {facts["yes_price"]:.0%}')
        section.append('D｜KiT '+KIT[result['d_view']])
        section.append('证据编号｜'+' '.join(aliases[key]+'='+html.escape(key) for key in evidence_ids))
        details.append('\n'.join(section))
    lines.append('<b>几点总结</b>')
    if complete:
        setup = [next(c['stance'] for c in r['judgment']['claims'] if c['claim']==CLAIMS[0]) for r in complete]
        risk = [next(c['stance'] for c in r['judgment']['claims'] if c['claim']==CLAIMS[2]) for r in complete]
        if len(set(risk))==1:
            common = '全部回撤风险'+RISK[risk[0]]
        else:
            common = f'{risk.count("SUPPORTED")} 只回撤风险偏高'
        if len(set(setup))==1:
            common += '，入场条件均'+LABELS[setup[0]]
        else:
            common += f'，{setup.count("SUPPORTED")} 只入场条件成立'
        lines.append('・'+common)
    else:
        lines.append('・本轮复核未完成，结论待确认')
    contracts = sum(r.get('c_status')=='AVAILABLE' for r in complete)
    c_failed = any('polymarket' in str(e).lower() or '预测市场' in str(e) for e in errors)
    if c_failed and not contracts:
        c_line = friendly_error('',source='C')
    elif contracts:
        c_line = f'预测市场 {contracts} 只股票有合格合约，仅供事件参考'
    else:
        c_line = '预测市场今天没有可用合约'
    lines.extend(['・'+c_line,'・KiT：'+KIT_SUMMARY])
    for message in dict.fromkeys(friendly_error(e) for e in errors if 'polymarket' not in str(e).lower() and '预测市场' not in str(e)):
        lines.append('・'+message)
    if details:
        details.append('KiT 说明｜0.51 与 0.41 是样本外回撤排序相关系数，不是命中率。')
        lines.append('<blockquote expandable>'+'\n\n'.join(details)+'</blockquote>')
    body = '\n'.join(lines)
    if len(body)>3900:
        raise ValueError('DEBATE_TELEGRAM_TOO_LONG')
    return body
