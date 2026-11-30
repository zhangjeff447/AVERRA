import json
from unittest.mock import patch

from reporting import DETAIL_BREAK
from sender import post, review_blocks, send


BODY = ('ETF 独立研究｜2026-11-09 15:30 ET\n研究结论｜WAIT\n'
        '标的｜复核结论\nQQQ｜短线偏弱\nSMH｜日线周线偏弱'
        '\n情景估值｜QQQ $589'+DETAIL_BREAK+'核验依据\n第二行')


def test_native_table_and_collapsed_details(tmp_path):
    config = tmp_path/'test.json'
    config.write_text('{"chat_id": 42, "token": "fixture"}')
    config.chmod(0o600)
    with patch('sender.post',return_value={'status':'SENT','native_table_confirmed':True}) as post:
        assert send(config,BODY)['native_table_confirmed']
        _,method,payload = post.call_args.args
    assert method=='sendRichMessage'
    assert payload['chat_id']==42
    blocks = payload['rich_message']['blocks']
    table = next(row for row in blocks if row['type']=='table')
    assert [[cell['text'] for cell in row] for row in table['cells']]==[
        ['标的','复核结论'],['QQQ','短线偏弱'],['SMH','日线周线偏弱']]
    assert all(cell['is_header'] for cell in table['cells'][0])
    assert blocks[-1]['type']=='details' and not blocks[-1].get('is_open')
    assert blocks[-1]['blocks'][0]['text']=='核验依据'
    assert blocks[-2]['text']=='情景估值｜QQQ $589'


def test_other_messages_keep_existing_transport(tmp_path):
    config = tmp_path/'test.json'
    config.write_text('{"chat_id": 42, "token": "fixture"}')
    config.chmod(0o600)
    assert review_blocks(BODY.replace('SMH｜','SPY｜')) is None
    with patch('sender.post',return_value={'status':'SENT'}) as post:
        send(config,'ETF 独立研究｜既有通知'+DETAIL_BREAK+'证据待确认')
        _,method,payload = post.call_args.args
    assert method=='sendMessage'
    assert payload['entities'][0]['type']=='expandable_blockquote'


def test_polymarket_is_a_native_table_row_and_receipt_checks_its_count():
    body=BODY.replace('\n情景估值','\nPolymarket｜半导体／政治政策／宏观经济 盘口待核实\n情景估值')
    blocks=review_blocks(body)
    table=next(block for block in blocks if block['type']=='table')
    assert len(table['cells'])==4
    assert [cell['text'] for cell in table['cells'][-1]]==[
        'Polymarket','半导体／政治政策／宏观经济 盘口待核实']
    assert blocks[-2]['text']=='情景估值｜QQQ $589'
    assert blocks[-1]['type']=='details'
    payload=dict(rich_message=dict(blocks=blocks))
    with patch('sender.build_opener') as opener:
        read=opener.return_value.open.return_value.__enter__.return_value.read
        for returned_cells,expected in ((table['cells'],True),(table['cells'][:-1],False)):
            reply=dict(ok=True,result=dict(message_id=1,rich_message=dict(blocks=[
                dict(type='table',cells=returned_cells)])))
            read.return_value=json.dumps(reply).encode()
            assert post('fixture','sendRichMessage',payload)['native_table_confirmed'] is expected


def test_voo_and_polymarket_are_both_native_rows():
    body=BODY.replace('标的｜复核结论\n','标的｜复核结论\nVOO｜收盘 $698.35 · 信号分化\n')
    body=body.replace('\n情景估值','\nPolymarket｜方向未确认\n情景估值')
    table=next(block for block in review_blocks(body) if block['type']=='table')
    assert [row[0]['text'] for row in table['cells']]==['标的','VOO','QQQ','SMH','Polymarket']
