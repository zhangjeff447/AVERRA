from datetime import datetime
import json

from reporting import valuation_lines


def test_valuation_only_displays_valid_dated_snapshot(tmp_path):
    path=tmp_path/'valuation.json'
    row=dict(price=647.05,center=589,cashflow_coverage=89.9)
    data=dict(as_of='2026-11-04',market_as_of='2026-11-05',available_at='2026-11-05T19:44:00-05:00',
              symbols=dict(QQQ=row,SMH=dict(price=446.48,center=350,cashflow_coverage=88.7)))
    path.write_text(json.dumps(data))
    def at(value):return datetime.fromisoformat(value)
    assert valuation_lines(path,at('2026-11-05T15:30:00-05:00'))==['估值｜快照待更新']
    text='\n'.join(valuation_lines(path,at('2026-11-06T15:30:00-05:00')))
    assert 'VOO 情景估值 待核实' in text and '情景估值 $350' in text and 'QQQ' not in text
    assert valuation_lines(path,at('2026-11-12T15:30:00-05:00'))==['估值｜快照待更新']
    path.write_text('{bad')
    assert valuation_lines(path,at('2026-11-06T15:30:00-05:00'))==['估值｜快照待更新']


def test_valuation_shows_centers_and_keeps_source_details_inside_fold():
    from reporting import DETAIL_BREAK, with_valuation
    message='ETF 独立研究'+DETAIL_BREAK+'宏观｜已核实'
    lines=['估值参考｜持仓 11-04 · 收盘 11-05',
           'QQQ 收盘 $647.05｜情景估值 $589｜现金流覆盖 90%',
           'SMH 收盘 $446.48｜情景估值 $350｜现金流覆盖 89%']
    summary,detail=with_valuation(message,lines).split(DETAIL_BREAK)
    assert summary.endswith('情景估值｜QQQ $589 · SMH $350')
    assert all(line in detail for line in lines)
    assert '宏观｜已核实' in detail


def test_duo_sender_encodes_fold_with_utf16_offsets(tmp_path, monkeypatch):
    import io
    import json
    from types import SimpleNamespace
    from reporting import DETAIL_BREAK
    import sender

    config=tmp_path/'telegram.json'
    config.write_text(json.dumps({'token':'test','chat_id':'test'}))
    config.chmod(0o600)
    requests=[]
    def open_request(request,timeout):
        requests.append(json.loads(request.data))
        return io.BytesIO(b'{"ok":true,"result":{"message_id":1}}')
    monkeypatch.setattr(sender,'build_opener',lambda *_:SimpleNamespace(open=open_request))
    body='ETF 独立研究 📊'+DETAIL_BREAK+'估值 & 证据'
    assert sender.send(config,body)['status']=='SENT'
    entity,=requests[0]['entities']
    start,length=entity['offset']*2,entity['length']*2
    assert entity['type']=='expandable_blockquote'
    assert requests[0]['text'].startswith('独立研究 📊')
    assert requests[0]['text'].encode('utf-16-le')[start:start+length].decode('utf-16-le')==DETAIL_BREAK[2:]+'估值 & 证据'
    sender.send(config,'ETF 独立研究｜历史纯文本')
    assert 'entities' not in requests[1]


def test_official_voo_metrics_independent_of_dcf(tmp_path):
    from reporting import DETAIL_BREAK, with_valuation

    path = tmp_path/'valuation.json'
    official = tmp_path/'voo-fundamentals.json'
    data = dict(symbol='VOO', provider='Vanguard', as_of='2026-09-30', pe=24.7, pb=5.3)
    official.write_text(json.dumps(data))
    at = datetime.fromisoformat('2026-11-13T15:30:00-05:00')
    body = 'ETF 独立研究'+DETAIL_BREAK+'宏观｜已核实'

    def preview():
        return with_valuation(body, valuation_lines(path, at)).split(DETAIL_BREAK)

    summary, detail = preview()
    assert '估值｜快照待更新' in summary
    assert 'VOO 官方估值｜市盈率 24.7× · 市净率 5.3×（2026-09-30）' in summary
    assert 'VOO 情景估值 待核实' in detail
    path.write_text(json.dumps(dict(
        as_of='2026-11-12', market_as_of='2026-11-12', available_at='2026-11-12T18:00:00-05:00',
        symbols={'SMH':dict(price=501.73, center=351, cashflow_coverage=89),
                 'QQQ':dict(price=688.17, center=591, cashflow_coverage=90)})))
    summary, detail = preview()
    assert '情景估值｜SMH $351' in summary and 'VOO 官方估值' in summary
    assert 'Vanguard' in detail and 'QQQ' not in summary+detail
    for changes in (dict(as_of='2026-01-01'), dict(as_of='2026-11-14'),
                    dict(symbol='QQQ'), dict(pe='NaN')):
        official.write_text(json.dumps(data | changes))
        summary, _ = preview()
        assert 'VOO 官方估值' not in summary and 'SMH $351' in summary
