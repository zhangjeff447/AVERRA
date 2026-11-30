from copy import deepcopy
from datetime import datetime, timezone
import io
import importlib.util
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch

import stock_debate as debate
import stock_debate_polymarket as api
from stock_debate_data import CLAIMS
from stock_debate_display import KIT_SUMMARY, friendly_error, render
from test_stock_debate import answer


def sample(ticker='FENC', d_view='NORMAL'):
    judgment=answer(['A:x'],True)
    judgment['plain_headline']='增长有支撑，追涨风险偏高'
    for row,reason in zip(judgment['claims'],('偏离21日均线17.6%','收入同比增长57.3%','20日上涨30.3%','11月27日公布财报')):
        row['plain_reason']=reason
    return dict(ticker=ticker,status='COMPLETE',judgment=judgment,
                final=dict(A=answer(['A:x']),B=answer(['B:x'])),
                c_status='NO_MATCHING_CONTRACT',d_view=d_view,evidence=[])


class DisplayTests(unittest.TestCase):
    def test_four_fixed_plain_lines_and_brief_headline(self):
        text=render('2026-11-19',[sample()])
        public=text.split('<blockquote')[0]
        self.assertIn('1. FENC：增长有支撑，追涨风险偏高',public)
        for label in ('现在能不能买：成立','基本面：成立','回撤风险：偏高','未来两周的事件：有，11月27日公布财报'):
            self.assertIn('・'+label,public)
        self.assertIn('（KiT：正常）',public)
        self.assertNotIn('A?',public)
        self.assertNotIn('A✓',public)
        self.assertNotIn('D 正常',public)
        self.assertNotIn('A:x',public)
        self.assertIn('A:x',text.split('<blockquote')[1])
        self.assertIn('B:x',text.split('<blockquote')[1])
        self.assertIn(KIT_SUMMARY,public)

    def test_risk_disagreement_annotation_and_agreement(self):
        self.assertIn('（KiT：正常）',render('2026-11-19',[sample()]))
        self.assertNotIn('（KiT：偏高）',render('2026-11-19',[sample(d_view='ELEVATED')]))
        item=sample();item['judgment']['claims'][2]['stance']='REFUTED'
        self.assertIn('回撤风险：不高',render('2026-11-19',[item]))

    def test_raw_errors_hidden_everywhere_in_message(self):
        error='ValueError:polymarket_response_too_large'
        text=render('2026-11-19',[dict(ticker='ABC',status='INCOMPLETE',reason=error)],[error])
        self.assertIn('预测市场今天数据读取失败，没有参考',text)
        self.assertNotIn(error,text)
        self.assertNotIn('ValueError',text)
        self.assertNotIn('polymarket_response_too_large',text)

    def test_old_sealed_result_remains_renderable(self):
        item=sample();item['judgment'].pop('plain_headline')
        for row in item['judgment']['claims']:row.pop('plain_reason')
        self.assertIn('1. FENC：',render('2026-11-19',[item]))

    def test_schema_only_adds_judge_display_fields(self):
        initial=debate.response_schema(False)
        judge=debate.response_schema(True)
        self.assertNotIn('plain_headline',initial['properties'])
        self.assertEqual(judge['properties']['plain_headline']['maxLength'],20)
        self.assertEqual(judge['properties']['claims']['items']['properties']['plain_reason']['maxLength'],30)
        self.assertEqual(judge['properties']['claims']['items']['properties']['claim']['enum'],list(CLAIMS))

    def test_field_bounds_and_gate_precedence(self):
        data=answer(['C:x'],True)
        data['plain_headline']='可以积极考虑入场'
        result=debate.enforce_judge(data,{'C:x':dict(role='C')})
        self.assertTrue(all(c['stance']=='UNRESOLVED' for c in result['claims']))
        self.assertTrue(all('证据不足' in c['plain_reason'] or '复核' in c['plain_reason'] for c in result['claims']))
        self.assertEqual(result['plain_headline'],'关键信息仍待确认')
        for location in ('headline','reason'):
            data=answer([],True)
            if location=='headline':data['plain_headline']='字'*21
            else:data['claims'][0]['plain_reason']='字'*31
            with self.assertRaises(ValueError):debate.validate(data,{},True)

    def test_all_common_verdicts_are_summarized(self):
        rows=[sample(f'S{i}') for i in range(5)]
        text=render('2026-11-19',rows)
        self.assertIn('全部回撤风险偏高',text)
        self.assertLess(len(text),3900)
        self.assertEqual(text.split('<b>几点总结')[0].count('\n・'),20)

    def test_hard_verdicts_match_the_previous_release(self):
        path=Path(__file__).resolve().parents[3]/'stock-abcd-20261118/candidate/stock_debate.py'
        spec=importlib.util.spec_from_file_location('previous_stock_debate',path)
        old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
        for roles in (('A',),('B',),('C',),('D',),('C','D'),('A','D')):
            evidence={role+':x':dict(role=role) for role in roles}
            current=answer(list(evidence),True)
            earlier=deepcopy(current);earlier.pop('plain_headline')
            for row in earlier['claims']:row.pop('plain_reason')
            before=old.enforce_judge(earlier,evidence)
            after=debate.enforce_judge(current,evidence)
            for left,right in zip(before['claims'],after['claims']):
                self.assertEqual(left,{k:v for k,v in right.items() if k!='plain_reason'})

    def test_visible_event_labels_distinguish_absence_from_unknown(self):
        item=sample()
        item['judgment']['claims'][3]['stance']='REFUTED'
        self.assertIn('未来两周的事件：没有',render('2026-11-19',[item]))
        item['judgment']['claims'][3]['stance']='UNRESOLVED'
        self.assertIn('未来两周的事件：没查到',render('2026-11-19',[item]))


class PaginationTests(unittest.TestCase):
    def test_response_larger_than_old_limit_is_valid(self):
        payload=json.dumps(dict(description='x'*800000)).encode()
        with patch.object(api,'build_opener',return_value=Mock(open=Mock(return_value=io.BytesIO(payload)))):
            self.assertEqual(len(api._get(api.GAMMA)['description']),800000)

    def test_oversized_response_is_still_bounded(self):
        response=io.BytesIO(b'x'*(api.MAX_RESPONSE_BYTES+1))
        with patch.object(api,'build_opener',return_value=Mock(open=Mock(return_value=response))):
            with self.assertRaisesRegex(ValueError,'response_too_large'):api._get(api.GAMMA)

    def test_two_small_pages_preserve_the_ten_event_scope(self):
        with patch.object(api,'_get',side_effect=[[dict(slug=str(i)) for i in range(5)],[dict(slug=str(i)) for i in range(5,10)]]) as get:
            rows=api.list_events('stocks')
            self.assertEqual(len(rows),10)
            self.assertEqual([call.kwargs['offset'] for call in get.call_args_list],[0,5])
            self.assertEqual([call.kwargs['limit'] for call in get.call_args_list],[5,5])

    def test_short_page_ends_pagination(self):
        with patch.object(api,'_get',return_value=[dict(slug='one')]) as get:
            self.assertEqual(len(api.list_events('stocks')),1)
            self.assertEqual(get.call_count,1)

    def test_one_tag_failure_does_not_suppress_other_tag(self):
        from stock_debate_witnesses import collect_c
        with patch.object(api,'list_events',side_effect=[ValueError('polymarket_response_too_large'),[]]) as get:
            rows=collect_c({'ABC':'Example Company'},1e12)
            self.assertEqual(get.call_count,2)
            self.assertIn('response_too_large',rows['ABC']['reasons'][0])


if __name__=='__main__':
    unittest.main()
