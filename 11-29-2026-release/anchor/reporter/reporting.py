"""Telegram summary of sealed analysis. Detailed evidence lives in the local report."""
DISCORD_LABEL = "Discord"

from datetime import date, datetime
from decimal import Decimal
import json
from zoneinfo import ZoneInfo

from engine.runtime.component_assessment import build, render

NY = ZoneInfo('America/New_York')

SYMBOLS = ('QQQ', 'SMH')
REVIEW_SYMBOLS = ('VOO', *SYMBOLS)
POLYMARKET_LABEL = 'Polymarket'
BOOK_REASONS = {'MISSING_TWO_SIDED_QUOTE':'缺买卖双边报价','STALE_OR_INVALID_TIME':'报价过期或时间异常',
                'SPREAD_TOO_WIDE':'价差过宽','INSUFFICIENT_DEPTH':'盘口深度不足','BOOK_UNAVAILABLE':'盘口接口暂不可用'}
TRENDS = {'UP': '↑', 'DOWN': '↓', 'FLAT': '→'}
DETAIL_BREAK = '\n\n详情｜点开展开\n'


def review_rows(conclusions):
    return ['标的｜复核结论',*(symbol+'｜'+conclusions[symbol] for symbol in REVIEW_SYMBOLS)]


def review_conclusions(verdict, cross_market=()):
    quote = next((row for row in cross_market if row['id']=='cross:B:VOO'),None)
    if quote:
        facts = quote['facts']
        voo = f"{quote['as_of'][5:]} 收盘 ${facts['close']:.2f} · 5日 {facts['change_5d_pct']:+.2f}%"
    else:
        voo = '收盘行情待核实'
    context = next((row['reason'] for row in (verdict or {}).get('cross_market_assessment',[])
                    if row['symbol']=='VOO'),None)
    voo += ' · '+(context or ('综合判断待确认' if verdict else '复核未完成'))
    if not verdict:
        return dict(VOO=voo,**dict.fromkeys(SYMBOLS,'复核未完成，证据待确认。'))
    by_symbol = {row['symbol']:row['reason'] for row in verdict.get('holdings_assessment',[])}
    by_symbol['VOO'] = voo
    findings = {row['claim_id']:row for row in verdict.get('findings',[])}
    for symbol in ('QQQ','SMH'):
        if symbol not in by_symbol:
            finding = findings.get(symbol+'_VALUATION_COMPLETE',{})
            by_symbol[symbol] = finding.get('reason') or '持仓结论待确认。'
    return by_symbol


def available_components(pair, sections, debate):
    supplement = (debate or {}).get('supplemental_facts',[])
    macro = dict(pair['b'].get('macro',{}))
    recovered, valuations = {}, {}
    for row in supplement:
        facts = row['facts']
        if row['id'].startswith('macro:B:FRED:'):
            key = facts['field']
            old = macro.get(key,{})
            old_date = (old.get('provenance') or {}).get('as_of') or ''
            if old.get('value') is None or facts['observed_on']>old_date or (
                    key=='inflation_yoy' and facts['observed_on']==old_date):
                macro[key] = dict(value=facts['value'])
                recovered[key] = facts
        elif row['id'] in ('derived:B:QQQ','derived:B:SMH'):
            valuations[row['scope'][0]] = row
    if recovered:
        revised = build(dict(pair['b'],macro=macro),cutoff=pair['data_cutoff'])['macro']
        sections = dict(sections,macro=revised)
    shown = {s:dict(v,holdings_available=False) if s in valuations else v
             for s,v in sections['valuations'].items()}
    lines = render(dict(sections,valuations=shown))
    if valuations:
        lines = [line.replace('缺项：','基金口径待核实：',1) if line.startswith('缺项：') else
                 line.replace('缺库存变化','缺全行业库存变化') if line.startswith('半导体：') else line
                 for line in lines]
    if recovered:
        dates = ' · '.join(label+' '+recovered[k]['observed_on'] for k,label in (
            ('fed_funds','联邦基金利率'),('dgs2','2年美债'),('dgs10','10年美债'),
            ('t10y2y','期限利差'),('nfci','NFCI'),('inflation_yoy','CPI（季调同比）')) if k in recovered)
        extra = []
        if 'dgs2' in recovered:
            extra.append(f"2年美债 {recovered['dgs2']['value']:.2f}%")
        if 't10y2y' in recovered:
            extra.append(f"10年−2年 {recovered['t10y2y']['value']:+.2f} 个百分点")
        lines.append('宏观补证｜FRED'+(' · '+' · '.join(extra) if extra else '')+'\n观测日期｜'+dates)
    for symbol,row in valuations.items():
        facts = row['facts']
        metrics = []
        for key,label,unit in (
                ('covered_trailing_pe','滚动市盈率','×'),('covered_price_to_sales','市销率','×'),
                ('covered_paired_eps_growth_pct','配对滚动EPS同比','%'),
                ('covered_fcf_yield_pct','自由现金流收益率','%')):
            item = facts.get(key)
            if item:
                metrics.append(f"{label} {item['value']:.2f}{unit}（覆盖 {item['nav_coverage_pct']:.1f}%）")
        if metrics:
            lines.append(f"{symbol} 成分样本｜持仓 {row['as_of']} · "+' · '.join(metrics))
        inventory = facts.get('inventory_proxy')
        if inventory and 'value_pct' in inventory:
            lines.append(f"SMH 成分库存天数同比 {inventory['value_pct']:+.2f}%｜"
                         f"{inventory['issuers']} 家 · 覆盖 {inventory['nav_coverage_pct']:.1f}% · 基金样本")
    return sections,lines


def credibility(card):
    """How much the KiT direction has earned so far, in plain words."""
    live = card['live']
    if live['matured'] >= 20:
        edge, basis = live['smh_dir_hit'] - card['oos_2026']['smh_up_base_rate'], f"实盘 {live['matured']} 期"
    else:
        edge, basis = card['oos_2026']['smh_dir_hit'] - card['oos_2026']['smh_up_base_rate'], '样本外'
    return ('参考价值低' if edge <= .05 else '参考价值一般' if edge <= .10 else '参考价值较高'), basis


def report_lines(rows):
    """Agent D (KiT): one plain summary line and one detail line. Opinion only."""
    if not rows:
        return None, None
    level, basis = credibility(rows[0]['scorecard'])
    shown = [f for f in rows if f.get('display')]
    if shown:
        summary = 'KiT 一个月展望｜' + ' · '.join(f"{f['fund']} {f['display']['label']}" for f in shown) + ' · ' + level
        parts = [f"{f['fund']} 中间 {f['display']['smoothed_median']:+.1%}，大概范围 {f['display']['range_lo']:+.0%}~"
                 f"{f['display']['range_hi']:+.0%}，同类判断历史上涨率 {f['display']['calibrated_up']:.0%}" for f in shown]
    else:
        summary = 'KiT 一个月展望｜' + ' · '.join(f"{f['fund']} 中间情景 {f['direct']['median_20d']:+.1%}" for f in rows) + ' · ' + level
        parts = [f"{f['fund']} 区间 {f['direct']['q05_20d']:+.1%}~{f['direct']['q95_20d']:+.1%}" for f in rows]
    card = rows[0]['scorecard']
    detail = ('KiT 详情｜' + ' ／ '.join(parts) + f"｜{basis}方向命中 {card['oos_2026']['smh_dir_hit']:.0%}，"
              f"一直猜涨 {card['oos_2026']['smh_up_base_rate']:.0%}｜5日平滑 · 仅供辩论，不下单")
    return summary, detail


STANCE = {'SUPPORTED': '偏高', 'REFUTED': '不高', 'UNRESOLVED': '待定'}
D_RISK = {'ELEVATED': '偏高', 'NORMAL': '正常', 'LOW': '偏低'}
C_STATUS = {'USABLE': '有合约', 'NO_QUALIFIED_CONTRACT': '无合格合约', 'ABSENT': '未参与'}


# Fixed drawdown-risk rule, decided by code rather than by the debate. Band = realized volatility of the
# last 20 sessions ÷ its 1-year median (same inputs Agent D seals each night). For each band: average
# maximum drawdown over the next 20 sessions, and how often it exceeded 5% / 10%. Daily adjusted closes
# 2016-02 … 2026-10, every session counted (overlapping windows). Report-only; never trades.
RISK_BANDS = ((0.80, '偏低'), (1.25, '正常'), (1.60, '偏高'), (float('inf'), '很高'))
RISK_HISTORY = {
    'VOO': {'偏低': (-2.8, 13, 0), '正常': (-3.0, 17, 4), '偏高': (-4.6, 28, 8), '很高': (-5.9, 41, 15)},
    'SMH': {'偏低': (-5.3, 43, 5), '正常': (-6.8, 56, 22), '偏高': (-8.3, 61, 33), '很高': (-9.8, 78, 42)},
}
RISK_HEADLINE = {'VOO': 5, 'SMH': 10}          # the drop size shown in the summary line
RULE_TO_STANCE = {'偏低': 'REFUTED', '正常': 'REFUTED', '偏高': 'SUPPORTED', '很高': 'SUPPORTED'}


def risk_rating(fund, risk):
    """(label, ratio) from the sealed realized-vol numbers, or None when they are missing or invalid."""
    try:
        ratio = float(risk['realized_vol_20d']) / float(risk['realized_vol_20d_median_1y'])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    if fund not in RISK_HISTORY or not 0 < ratio < 50:
        return None
    return next(label for cap, label in RISK_BANDS if ratio < cap), ratio


def rule_lines(debate):
    """Summary and detail lines of the fixed rule, plus {fund: label}."""
    summary, details, labels = [], [], {}
    for f in (debate or {}).get('model_forecasts', []):
        fund = f.get('fund')
        rated = risk_rating(fund, f.get('risk') or {})
        if not rated:
            continue
        label, ratio = rated
        labels[fund] = label
        mdd, p5, p10 = RISK_HISTORY[fund][label]
        cut = RISK_HEADLINE[fund]
        summary.append(f"{fund} {label}｜近20日波动是常态的 {ratio:.2f} 倍 · 历史同类：一个月内平均最大回撤 {mdd:.1f}%，"
                       f"跌超{cut}% 的概率 {p5 if cut == 5 else p10}%")
        details.append(f"{fund} 回撤规则｜{label}（波动倍数 <0.80 偏低 · 0.80–1.25 正常 · 1.25–1.60 偏高 · ≥1.60 很高）"
                       f"｜历史同类：一个月内平均最大回撤 {mdd:.1f}% · 跌超5% {p5}% · 跌超10% {p10}%｜2016–2026 回测")
    if summary:
        summary.insert(0, '回撤风险｜未来一个月（固定规则，按历史数据）')
    return summary, details, labels


def risk_lines(debate):
    """Fixed-rule drawdown risk first, then the four-way view (A/B/C/D, then the judge)."""
    summary, details, labels = rule_lines(debate)
    board = (debate or {}).get('risk_debate')
    if not board:
        return summary, details
    c = C_STATUS.get(debate.get('c_status'), '未参与')
    done = bool(debate.get('adjudication'))
    summary.append('四方辩论｜未来一个月回撤风险' + ('' if done else '（复核未完成）'))
    coverage = next((f['scorecard']['oos_2026'].get('band90_coverage') for f in debate.get('model_forecasts', [])
                     if f.get('scorecard')), None)
    for fund in ('SMH', 'VOO'):
        row = board.get(fund)
        if not row:
            continue
        d = D_RISK.get(row.get('D'), '无数据')
        if done:
            summary.append(f"{fund}｜A {STANCE.get(row.get('A'), '—')} · B {STANCE.get(row.get('B'), '—')} · C {c} · D {d}"
                           f" → 裁判 {STANCE.get(row.get('judge'), '—')}")
            reason = row.get('judge_reason') or ''
            note = row.get('judge_note') if row.get('judge') == 'UNRESOLVED' else ''
            details.append(f"{fund} 回撤裁决｜{reason[:80]}" + (f"（{note[:60]}）" if note else ''))
            label = labels.get(fund)
            if label and row.get('judge') != RULE_TO_STANCE[label]:
                why = ''
                if row.get('D') in ('NORMAL', 'LOW') and RULE_TO_STANCE[label] == 'SUPPORTED':
                    why = 'KiT 预测未来波动不高，但实际波动已经很大' + (
                        f'；KiT 的 90% 区间历来只覆盖 {coverage:.0%} 的结果，偏窄，容易低估风险' if coverage else '')
                details.append(f"{fund} 规则与辩论不一致｜以规则为准：{label}；辩论 {STANCE.get(row.get('judge'), '—')}"
                               + (f'（{why}）' if why else ''))
        else:
            summary.append(f"{fund}｜D {d} · 其余待复核")
    shown = []
    for f in debate.get('model_forecasts', []):
        r = f.get('risk')
        if r:
            base = r['realized_vol_20d_median_1y']
            shown.append(f"{f['fund']} 近20日实际波动 {r['realized_vol_20d']:.0%}（常态 {base:.0%} 的 {r['realized_vol_20d'] / base:.2f} 倍）"
                         f" · KiT 预测未来20日 {f['direct']['vol_20d']:.0%}（{r['kit_vol_ratio']:.2f} 倍）"
                         f" · 距一年高点 {r['drawdown_from_1y_high']:+.0%}")
    if shown:
        edge = debate['model_forecasts'][0]['scorecard']['oos_2026']['vol_rank_edge']
        details.append('D 风险依据｜' + ' ／ '.join(shown) +
                       ('｜波动排序样本外优于历史波动' if edge > 0 else '｜波动排序未优于历史波动'))
    for ask in debate.get('witness_answers', [])[:3]:
        who = {'AGENT_D':'D','AGENT_C':'C','AGENT_E':'E'}.get(ask['source_id'],'?')
        details.append(f"{ask['requested_by']} 追问 {who}｜{ask['question'][:40]}" + ('（已作答）' if ask['answered'] else '（无可答数据）'))
    return summary, details


def with_official(body, line):
    """Every window shows VOO's fund-level valuation; the final window already adds it with the snapshot."""
    summary, divider, details = body.partition(DETAIL_BREAK)
    if not line or not divider or not body.startswith('ETF 独立研究') or line in body:
        return body
    return summary + '\n' + line + divider + details


def message(day, slot, pair, review, debate=None, *, a_evidence=None):
    a = pair['a']
    sections = review['report'].get('components') or build(pair['b'],cutoff=pair.get('data_cutoff'))
    sections, component_lines = available_components(pair,sections,debate)
    lines = [f'独立研究｜{day} {slot} ET']
    trends = '中期均线｜'+' · '.join(s+TRENDS.get(a['symbols'][s]['trend'],'?') for s in SYMBOLS)
    verdict = debate.get('adjudication') if debate else None
    if debate and not debate.get('adjudication'):
        lines.append('复核未完成 · 证据待确认')
    elif debate:
        lines.append('复核完成 · 增强买入证据不足')
    else:
        lines.append(trends)
        lines.append('增强买入证据不足')
    if debate:
        lines.extend(review_rows(review_conclusions(verdict,debate.get('cross_market',[]))))
    mode = pair['decision']['mode']
    baseline = {'BUY_NORMAL':'正常投入参考','BUY_MORE':'增加投入参考','BUY_LESS':'减少投入参考'}.get(mode,mode)
    details = ['技术数据｜'+a['date']+' 完整收盘', '模型基准｜'+baseline]
    notices, theme_states, scheduled_views = [], {}, []
    has_quote = False
    for event in (debate or {}).get('prediction_events',[]):
        label = event['label']
        category = event.get('category')
        prefix = f'Agent C｜{category}｜' if category else 'Agent C｜Polymarket｜'
        if category:
            status = {'OBSERVATION_ONLY':'仅观察','QUALITY_UNVERIFIED':'盘口待核实',
                      'NO_MATCHING_CONTRACT':'无合格合约','BUDGET_DEFERRED':'请求额度不足',
                      'SOURCE_UNAVAILABLE':'来源暂不可用','COVERED_IN_OTHER_THEME':'同一事件已合并'}.get(
                          event['status'],'待核实')
            direction=event.get('joint_view',status)
            if direction=='成交待核实' and event.get('trade_sample_checked'):
                direction='成交不足，方向未确认'
            theme_states.setdefault(direction,[]).append(category)
        elif event.get('joint_view'):
            scheduled_views.append(event['joint_view'])
        notice = event['notice']
        if notice == 'LOCKED':
            lock = event['active_lock']
            yes = lock['side'] == 'Yes'
            tilt = lock['yes_price'] if yes else 1-lock['yes_price']
            confirmation = ' · '+event['joint_view'] if event.get('joint_view') else ''
            notices.append(f"价格预判已锁定 · {label} · 倾向{'成立' if yes else '不成立'} {tilt:.1%}{confirmation}")
        elif notice == 'WITHDRAWN':
            notices.append(f"预判撤回 · {label} · 赔率反转")
        elif notice == 'SETTLED':
            match = {True:' · 与预判一致',False:' · 与预判不同',None:''}[event['matches_lock']]
            outcome = '成立' if event['outcome'] == 'Yes' else '不成立'
            notices.append(f"合约结算 · {label} · {outcome}{match}")
        support = event.get('trade_support')
        flow = ''
        if support:
            if support['yes_share'] is None:
                flow = ' · 成交不足，方向未确认' if event.get('trade_sample_checked') else ' · 成交待核实'
            else:
                flow = f" · 近3小时成交样本偏是 {support['yes_share']:.1%}（{support['fills']}笔）"
        if 'yes_price' in event:
            has_quote = True
            observed = datetime.fromisoformat(event['observed_at']).astimezone(NY).strftime('%H:%M')
            timing = ' · 仅观察' if event['status']=='OBSERVATION_ONLY' else ''
            if support and support['yes_share'] is not None:
                flow += ' · '+event['joint_view']
            details.append(f"{prefix}{label} · 盘口是 {event['yes_price']:.1%} · {observed} ET{timing}{flow}")
        elif event['status'] == 'QUALITY_UNVERIFIED':
            reasons='／'.join(BOOK_REASONS[code] for code in dict.fromkeys(event.get('quality_reasons',[]))
                              if code in BOOK_REASONS)
            attempts=f"已查 {event['contracts_checked']} 个合约 · " if event.get('contracts_checked') else ''
            quota=' · 余下候选待查（额度）' if event.get('quote_budget_limited') else ''
            details.append(f"{prefix}{label} · {attempts}{reasons or '盘口待核实'}{quota}{flow}")
        elif event['status'] == 'AWAITING_SETTLEMENT':
            details.append(f"{prefix}{label} · 等待合约结算")
        elif category:
            status = {'NO_MATCHING_CONTRACT':'本轮无符合条件的合约','BUDGET_DEFERRED':'本轮请求额度不足',
                      'SOURCE_UNAVAILABLE':'来源暂不可用','COVERED_IN_OTHER_THEME':'同一事件已合并'}.get(event['status'])
            if status:
                details.append(f'{prefix}{status}')
    if debate:
        themes = ['／'.join(categories)+' '+status for status,categories in theme_states.items()]
        fallback = '盘口已更新' if has_quote else '本轮暂无可用预测市场证据'
        lines.append(POLYMARKET_LABEL+'｜'+'；'.join(notices or themes or scheduled_views or [fallback]))
    model_summary, model_detail = report_lines((debate or {}).get('model_forecasts', []))
    if model_summary:
        lines.append(model_summary)
        details.append(model_detail)
    risk_summary, risk_detail = risk_lines(debate)
    lines.extend(risk_summary)
    details.extend(risk_detail)
    if sections['macro']['assessment'] == 'PRESSURE':
        lines.append('宏观压力升高')
    if 'cross_market' in (debate or {}):
        quotes = {r['facts']['instrument']:r for r in debate['cross_market']}
        displayed = []
        for key,label in (('DXY','美元 DXY'),('GLD','黄金代理 GLD'),('VOO','标普500 VOO'),('WTI','WTI 原油期货')):
            if key not in quotes:
                displayed.append(label+' 待核实')
                continue
            row = quotes[key]
            fact = row['facts']
            price = ('' if key=='DXY' else '$')+f"{fact['close']:.2f}"
            if key=='WTI':
                price+='/桶'
            displayed.append(f"{label} {price} · 1日 {fact['change_1d_pct']:+.2f}% · "
                             f"5日 {fact['change_5d_pct']:+.2f}%（{row['as_of']}）")
        details.append('跨市场｜'+' ／ '.join(displayed))
    views = {'RISK_UP':'风险上升','RISK_DOWN':'风险下降','MIXED':'信号分化',
             'NO_CHANGE':'判断维持','INSUFFICIENT':'证据不足'}
    for key,label in (('prediction_assessment','事件影响'),('cross_market_assessment','跨市场复核')):
        for impact in (verdict or {}).get(key,[]):
            details.append(f"{label}｜{impact['symbol']} {views[impact['view']]} · {impact['reason']}")
    if debate:
        details.append(trends)
    if a_evidence is not None:
        minute={r['scope'][0]:r['facts'] for r in a_evidence if r['kind']=='intraday_report_only'}
        daily={r['scope'][0]:r['facts']['sessions'] for r in a_evidence if r['kind']=='independent_price_history'}
        market=[]
        for symbol in SYMBOLS:
            fact=minute.get(symbol)
            if fact is None:
                market.append(symbol+' 待确认')
                continue
            events=fact['events']
            labels=[label for key,label in (('support_break','跌破'),('support_reclaim','收复'),('volume_breakout','放量突破')) if key in events]
            market.append(symbol+' '+('／'.join(labels) if labels else '无确认事件'))
            details.append(f"{symbol} 盘中至 {fact['through'][11:16]}｜支撑 ${fact['support']:.2f} · 突破 ${fact['breakout']:.2f}")
        details.append('盘中｜'+' · '.join(market))
        if daily:
            details.append('双源日线｜'+' · '.join(f'{symbol} {days}日' for symbol,days in daily.items() if symbol in SYMBOLS))
    details.extend(line for line in component_lines if 'TQQQ' not in line)
    if debate:
        details.append(f"证据复核｜{debate['status']} · {debate.get('rounds',0)} 阶段 · {debate.get('model_calls',0)} 次模型调用")
        if debate.get('stop_reason')=='RESERVED_FOR_ADJUDICATION':
            details.append('时间分配｜优先完成最终裁决，未继续检索或修订')
        if debate.get('research_signal'):
            details.append('研究信号｜'+str(debate['research_signal']))
        weights=debate.get('forecast_sample_weights',{})
        if weights:
            coverage=' · '.join(f'{s} {weights[s]:.1f}%' for s in ('QQQ','SMH') if s in weights)
            details.append('美元季度盈利预测样本｜'+coverage+' · 基金估值仍按完整证据验收')
        smh=debate.get('smh_forecast_coverage')
        if smh:
            details.append(f"SMH 盈利预测覆盖｜原生美元 {smh['native_usd_pct']:.2f}% · 含汇率换算 "
                           f"{smh['usd_equivalent_pct']:.2f}% · 持仓 {smh['holdings_as_of']}")
            if smh['common_12m_status']=='UNVERIFIED_FISCAL_PERIOD_DATES':
                details.append('SMH 基金级远期市盈率｜财季期限待核验')
        technicals=debate.get('technical_holdings')
        if technicals:
            coverage=[]
            periods=('daily','five_sessions','weekly','monthly')
            for fund in ('QQQ','SMH'):
                view=technicals['funds'].get(fund)
                if view is None:
                    coverage.append(fund+' 待核实')
                    continue
                counts='/'.join(str(view['periods'][p]['covered']) for p in periods)
                coverage.append(f'{fund} {counts}')
                up='/'.join(f"{view['periods'][p]['UP_weight_pct']:.1f}%" for p in periods)
                down='/'.join(f"{view['periods'][p]['DOWN_weight_pct']:.1f}%" for p in periods)
                details.append(f"{fund} 技术广度｜持仓 {view['as_of']} · 占基金权重 偏强 {up} · 偏弱 {down}")
            details.append('前十大技术｜'+' · '.join(coverage)+'（日/5日/周/月）')
            details.append(f"前十大技术｜日线截至 {technicals['as_of']} · {technicals['unique_issuers']} 家去重 · 每周期最多 10 家")
        elif 'technical_holdings' in debate:
            details.append('前十大技术｜数据待核实')
        top_holdings=debate.get('top_holdings')
        if top_holdings is not None:
            for fund in ('QQQ','SMH'):
                if fund not in top_holdings:
                    details.append(f'{fund} 前五家公司｜持仓待核实')
        if 'holdings_companies' in debate:
            details.extend(f"{fund} 前五家公司｜{focus['as_of']} · 合计 {focus['top_weight_pct']:.1f}%"
                           for fund,focus in top_holdings.items())
            details.append('公司及权重｜'+' · '.join('/'.join(c['symbols'])+' '+ '/'.join(
                f'{fund} {weight:.1f}%' for fund,weight in c['weights_pct'].items())
                +('' if c['has_filing'] else '（财报待补）') for c in debate['holdings_companies']))
        else:
            for fund, focus in (top_holdings or {}).items():
                companies=' · '.join('/'.join(c['symbols'])+f" {c['weight_pct']:.1f}%"+('' if c['has_filing'] else '（财报待补）')
                                     for c in focus['companies'])
                details.append(f"{fund} 前五家公司｜{focus['as_of']} · 合计 {focus['top_weight_pct']:.1f}%｜"+companies)
        if verdict:
            details.append('裁决｜'+verdict['summary'][:250])
            views={'RISK_UP':'风险上升','RISK_DOWN':'风险缓和','MIXED':'多空交织',
                   'NO_CHANGE':'判断维持','INSUFFICIENT':'证据不足'}
            news=verdict.get('news_assessment',[])
            if news:
                details.append('新闻复核｜'+' · '.join(n['symbol']+' '+views[n['view']] for n in news))
                details.extend(n['symbol']+' 新闻｜'+n['reason'] for n in news)
                for item in debate.get('news_citations',[])[:3]:
                    stamp=item['published_at']
                    if item.get('published_timestamp'):
                        stamp=datetime.fromisoformat(item['published_timestamp']).astimezone(NY).strftime('%m-%d %H:%M ET')
                        stamp+=' · '+item['publisher']
                    details.append('新闻依据｜'+stamp+' '+item['title'][:75]+' '+item['url'])
            elif debate.get('news_sources'):
                details.append('新闻复核｜待形成判断')
        if debate.get('news_sources'):
            sources=debate['news_sources']
            checked=sum(status in ('READY','READY_PARTIAL','NO_RELEVANT_ITEM') for status in sources.values())
            reused=sum(status.startswith('CACHED') for status in sources.values())
            details.append(f"新闻来源｜{checked} 刷新 · {reused} 复用 · {len(sources)-checked-reused} 待核实 · {debate.get('news_evidence_count',0)} 条证据")
            if 'moomoo-breaking' in sources:
                status=sources['moomoo-breaking']
                label=('已完成本轮扫描' if status=='READY' else '部分标的已查' if status=='READY_PARTIAL'
                       else '沿用仍有效的早前新闻' if status.startswith('CACHED') else '本轮待核实')
                details.append('moomoo 突发新闻｜'+label)
        if not verdict:
            code = debate.get('error_code') or debate.get('error_type','证据或模型不可用')
            details.append('原因｜'+{
                'research_model_timeout':'模型响应超时',
                'debate_wall_budget':'研究时间用完',
                'model_context_budget':'证据输入超过模型上限',
                'confident_revision_without_new_source':'修订缺少新来源',
            }.get(code,code))
    details.append('增配依据｜尚未验证 · 至少252个交易日的前瞻验证，与普通定投按同等风险、扣除成本和税后比较')
    details.append('报告范围｜仅分析')
    return '\n'.join(lines) + DETAIL_BREAK + '\n'.join(details)


def with_valuation(body, lines):
    summary, divider, details = body.partition(DETAIL_BREAK)
    official = next((line for line in lines if line.startswith('VOO 官方估值｜')), None)
    scenarios = [line for line in lines if '情景估值 ' in line
                 and not (official and line == 'VOO 情景估值 待核实')]
    if scenarios:
        centers = [line.split()[0]+' '+line.split('情景估值 ',1)[1].split('｜',1)[0] for line in scenarios]
        summary += '\n情景估值｜'+' · '.join(centers)
    else:
        summary += '\n'+lines[0]
    if official and official not in summary:
        summary += '\n'+official
    if scenarios or official:
        folded = [line for line in lines if line != official and (scenarios or line != lines[0])]
        if official:
            folded.append('VOO 估值来源｜Vanguard 季度基金资料')
        details = '\n'.join(folded) + ('\n'+details if details else '')
        return summary + DETAIL_BREAK + details
    return summary+divider+details


def failure(day, slot, status):
    label = {'MISSED':'错过窗口','TIMEOUT':'分析超时',
             'INTERRUPTED_NO_REPLAY':'分析中断'}.get(status,'分析失败')
    return f'ETF 独立研究｜{day} {slot} ET\nWAIT · {label} ({status})'


def voo_fundamentals(path, day):
    if path is None:
        return None
    try:
        row = json.loads(path.with_name('voo-fundamentals.json').read_text())
        as_of = date.fromisoformat(row['as_of'])
        pe, pb = (Decimal(str(row[key])) for key in ('pe','pb'))
        if (row['symbol'] == 'VOO' and row['provider'] == 'Vanguard'
                and 0 <= (day-as_of).days <= 130
                and all(value.is_finite() and value > 0 for value in (pe,pb))):
            return f'VOO 官方估值｜市盈率 {pe:.1f}× · 市净率 {pb:.1f}×（{as_of:%Y-%m-%d}）'
    except (OSError, ValueError, ArithmeticError, TypeError, KeyError):
        pass
    return None


def valuation_lines(path, at):
    day = at.astimezone(NY).date()
    official = voo_fundamentals(path, day)
    fallback = ['估值｜快照待更新'] + ([official, 'VOO 情景估值 待核实'] if official else [])
    try:
        snapshot = json.loads(path.read_text())
        as_of = date.fromisoformat(snapshot['as_of'])
        price_day = date.fromisoformat(snapshot['market_as_of'])
        published = datetime.fromisoformat(snapshot['available_at'])
        if not (as_of <= price_day <= day and 0 <= (day-as_of).days <= 7 and published <= at):
            return fallback
        lines = [f'估值参考｜持仓 {as_of:%m-%d} · 收盘 {price_day:%m-%d}']
        for symbol in ('VOO', 'SMH'):
            row = snapshot['symbols'].get(symbol)
            if row is None:
                lines.append(f'{symbol} 情景估值 待核实')
                continue
            price, center, coverage = (Decimal(str(row[k])) for k in ('price','center','cashflow_coverage'))
            if not all(n.is_finite() for n in (price,center,coverage)) or min(price,center) <= 0 or not 0 < coverage <= 100:
                raise ValueError('invalid_valuation_display')
            line = f'{symbol} 收盘 ${price:.2f}｜情景估值 ${center:.0f}｜现金流覆盖 {coverage:.0f}%'
            if snapshot.get('model') == 'DCF_FCF_V1':
                low, high = Decimal(str(row['low'])), Decimal(str(row['high']))
                if not 0 <= low <= center <= high or not high.is_finite():
                    raise ValueError('invalid_valuation_range')
                line += f'｜情景区间 ${low:.0f}–${high:.0f}'
                growth = row.get('market_implied_growth')
                if growth is not None:
                    implied = Decimal(str(growth))
                    if implied.is_finite():
                        line += f'｜市场隐含增长 {implied:.1%}'
            lines.append(line)
        return lines + ([official] if official else [])
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        return fallback
