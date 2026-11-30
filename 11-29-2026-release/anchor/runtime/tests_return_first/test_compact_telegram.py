from etf.telegram_reports import decision, fill_message


def test_verified_cash_below_broker_minimum_is_explained_without_hiding_approval():
    result=dict(reason='WAIT_POLICY_OR_SESSION_USED',cash_basis='VERIFIED_CURRENT',safe_cash='0.32')
    assert '可用自有资金 $0.32，低于券商最低买入额 $1.00' in decision(result)
    assert '低于券商最低买入额' not in decision(dict(result,cash_basis='PRE_ORDER'))
    assert '低于券商最低买入额' not in decision(dict(result,safe_cash='1.00'))
    assert '请在 Robinhood 查看审批' in decision(dict(result,reason='WAIT_PENDING_APPROVAL'))


def test_approval_and_unknown_are_distinct_and_show_user_action():
    plan = dict(symbol='QQQ', side='BUY', amount='23.50')
    for status, label in [('AWAITING_USER_APPROVAL','请打开 Robinhood'),
                          ('EXECUTION_UNKNOWN','订单状态待核查'),
                          ('SUBMITTED','已提交 · 待成交')]:
        msg = decision(dict(executions=[dict(plan=plan,execution=dict(status=status))]))
        assert label in msg and '计划 $23.50' in msg and '已成交' not in msg
        assert len(msg.splitlines()) == 2
    assert 'ETF 账户成交｜买入 QQQ $10.00' in fill_message(
        plan, dict(price='100',quantity='.1',timestamp='2026-11-05T15:05:00Z'),{},'')


def test_existing_sender_passes_correct_expansion_offsets(monkeypatch):
    from types import SimpleNamespace
    import requests
    from etf.service_reports import send
    from etf.telegram_reports import DETAIL_BREAK
    payloads=[]
    def stub(*args, json, **kwargs):
        payloads.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {'ok':True,'result':{'message_id':1}})
    monkeypatch.setattr(requests,'post',stub)
    adapter=SimpleNamespace(telegram_chat_id='test',telegram_bot_token='test')
    body='ETF 决策 📊\nWAIT'+DETAIL_BREAK+'完整 & 原因 <核实>'
    assert send(body,adapter)['state']=='SENT'
    entity,=payloads[0]['entities']
    start,length=entity['offset']*2,entity['length']*2
    assert entity['type']=='expandable_blockquote'
    assert body.encode('utf-16-le')[start:start+length].decode('utf-16-le')==DETAIL_BREAK[2:]+'完整 & 原因 <核实>'
    send('ETF 决策｜历史纯文本',adapter)
    assert 'entities' not in payloads[1]


def test_decision_reads_only_eligible_valuation_snapshot(tmp_path):
    import json
    from datetime import datetime, timedelta
    from etf.telegram_reports import decision_notification, DETAIL_BREAK

    now = datetime.fromisoformat('2026-11-06T10:05:00-05:00')
    path = tmp_path/'valuation.json'
    snapshot = {'as_of':'2026-11-04','market_as_of':'2026-11-05',
                'available_at':'2026-11-05T22:00:00-05:00',
                'symbols':{'QQQ':{'center':589,'cashflow_coverage':89.9},
                           'SMH':{'center':350,'cashflow_coverage':88.7}}}
    path.write_text(json.dumps(snapshot))
    def preview(at):
        return decision_notification({'reason':'WAIT_PENDING_APPROVAL'},tmp_path,at,valuation_path=path)
    summary,detail = preview(now).split(DETAIL_BREAK)
    assert '请在 Robinhood 查看审批' in summary
    assert '情景估值｜QQQ $589 · SMH $350' in summary
    assert '仅报告' in detail
    assert '情景估值｜待更新' in preview(now+timedelta(days=8))
    snapshot['available_at']='2026-11-06T11:00:00-05:00'
    path.write_text(json.dumps(snapshot))
    assert '情景估值｜待更新' in preview(now)
