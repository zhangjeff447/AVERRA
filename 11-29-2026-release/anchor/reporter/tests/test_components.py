"""Partial evidence stays useful without changing original votes or proof gates."""
import copy
from datetime import datetime
import json
from pathlib import Path
import sys
import unittest
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'research'))
from engine.runtime.component_assessment import build,coverage,render
from reporting import message
from debate import seed
import integration
from ledger import seal,digest

PAIR=ROOT/'engine/state/analysis/2026-10-26/15-30/sealed-pair.json'
CUTOFF='2026-10-26T19:30:00+00:00'


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.pair=json.loads(PAIR.read_text());self.b=copy.deepcopy(self.pair['b'])
    def test_macro_remains_available_when_valuations_incomplete(self):
        result=build(self.b,cutoff=CUTOFF)
        self.assertEqual(result['macro']['status'],'AVAILABLE')
        self.assertEqual(result['valuations']['QQQ']['status'],'PARTIAL')
        self.assertFalse(result['enhanced_buy_authorized'])
    def test_macro_pressure_independent_of_valuation(self):
        self.b['macro']['nfci']['value']=.7
        self.assertEqual(build(self.b,cutoff=CUTOFF)['macro']['assessment'],'PRESSURE')
    def test_missing_macro_not_presented_as_complete(self):
        self.b['macro']['inflation_yoy']['value']=None
        r=build(self.b,cutoff=CUTOFF)
        self.assertEqual(r['macro']['status'],'PARTIAL')
        self.assertEqual(r['macro']['assessment'],'UNDETERMINED')
    def test_sales_growth_does_not_invent_inventory_or_expansion(self):
        s=build(self.b,cutoff=CUTOFF)['semiconductor']
        self.assertEqual(s['sales_direction'],'GROWING')
        self.assertEqual(s['cycle'],'UNDETERMINED')
        self.assertIn('inventory_days_yoy',s['missing'])
    def test_reported_pe_is_not_silently_trailing_pe(self):
        p=self.b['symbols']['QQQ']['provenance']['forward_pe']
        c={'QQQ':dict(reported_pe=29.48,as_of='2026-09-30',source={'source_url':p['source_url'],
            'sha256':p['raw_sha256'],'retrieved_at':p['available_at']})}
        r=build(self.b,context=c,cutoff=CUTOFF)['valuations']['QQQ']
        self.assertNotIn('pe',r['usable'])
        self.assertFalse(r['reported_pe_context']['used_as_trailing_pe'])
        self.assertEqual(r['gap_reasons']['pe'],'REPORTED_HORIZON_UNVERIFIED')
    def test_unlinked_or_future_reported_pe_not_admitted_as_context(self):
        c={'QQQ':dict(reported_pe=29.48,as_of='2027-01-01',source={'source_url':'https://www.invesco.com'})}
        self.assertNotIn('reported_pe_context',build(self.b,context=c,cutoff=CUTOFF)['valuations']['QQQ'])
    def test_constituent_coverage_is_absolute_not_renormalized(self):
        item=dict(value=10,provider='nasdaq',source_url='https://www.nasdaq.com',methodology='verified test',
                  available_at='2026-10-01T00:00:00+00:00',as_of='2026-09-30')
        h=dict(holdings=[dict(symbol='A',weight=.4,metrics={'ps':item}),dict(symbol='B',weight=.6,metrics={})])
        self.assertEqual(coverage(h,datetime.fromisoformat(CUTOFF))['ps'],.4)
        h['holdings'][0]['metrics']['ps']['available_at']='2027-01-01T00:00:00+00:00'
        self.assertEqual(coverage(h,datetime.fromisoformat(CUTOFF))['ps'],0)
    def test_duplicate_holdings_cannot_inflate_coverage(self):
        h=dict(holdings=[dict(symbol='A',weight=.4,metrics={}),dict(symbol='A',weight=.4,metrics={})])
        self.assertTrue(all(x==0 for x in coverage(h,datetime.fromisoformat(CUTOFF)).values()))
    def test_same_month_history_not_counted_twice_or_future_counted(self):
        raw=self.b['symbols']['SMH']['provenance'];basis=raw['pe']['methodology']
        raw['pe_history']=[dict(value=30,underlying='SMH',methodology=basis,as_of=day,available_at=at) for day,at in
            [('2026-08-01','2026-08-02T00:00:00+00:00'),('2026-08-31','2026-09-01T00:00:00+00:00'),('2026-07-31','2027-01-01T00:00:00+00:00')]]
        r=build(self.b,cutoff=CUTOFF)
        self.assertEqual(r['valuations']['SMH']['comparable_history_months'],1)
        self.assertEqual(r['performance']['status'],'NOT_VERIFIED')
    def test_empty_values_remain_missing_and_no_nan(self):
        self.b['symbols']['QQQ']['values']={}
        r=build(self.b,cutoff=CUTOFF)
        self.assertEqual(r['valuations']['QQQ']['status'],'MISSING')
        self.assertEqual(len(r['valuations']['QQQ']['missing']),8)
    def test_build_never_mutates_original_pair_or_votes(self):
        old=copy.deepcopy(self.pair);build(self.pair['b'],cutoff=CUTOFF)
        self.assertEqual(self.pair,old)
    def test_b_sections_not_leaked_into_a_initial_context(self):
        sections=build(self.b,cutoff=CUTOFF);old=copy.deepcopy(self.pair)
        _,own=seed(self.pair,sections)
        self.assertNotIn('component_assessment',own['A'])
        self.assertEqual(own['B']['component_assessment'],sections)
        self.assertEqual(self.pair,old)
    def test_daily_report_separates_performance_and_runtime(self):
        review=dict(report={'components':build(self.b,cutoff=CUTOFF)})
        body=message('2026-10-26','15:30',self.pair,review,dict(status='STOP_NO_NEW_EVIDENCE',rounds=2,model_calls=5,
            research_signal='WAIT',adjudication=dict(summary='有限支持，不代表增强买入',findings=[])))
        self.assertIn('复核完成',body)
        self.assertIn('增强买入证据不足',body)
        summary, details=body.split('\n\n详情｜点开展开\n',1)
        self.assertEqual(len(summary.splitlines()),7)
        self.assertIn('Polymarket｜',summary)
        self.assertEqual([line.partition('｜')[0] for line in summary.splitlines()[-5:]],
                         ['标的','VOO','QQQ','SMH','Polymarket'])
        self.assertIn('宏观',details)
        self.assertIn('至少252个交易日的前瞻验证，与普通定投按同等风险、扣除成本和税后比较',details)
        self.assertIn('有限支持',details)
        self.assertIn('模型基准',details)
        self.assertNotIn('研究结论：WAIT',body)
        self.assertNotIn('QQQ｜BUY',body)
        self.assertLess(len(body),4096)
    def test_failure_not_presented_as_completed_debate(self):
        body=message('2026-10-26','15:30',self.pair,{'report':{}},dict(status='DEBATE_INCOMPLETE',error_type='TimeoutError'))
        self.assertIn('复核未完成',body);self.assertNotIn('复核完成',body)
    def test_naive_cutoff_rejected(self):
        with self.assertRaises(ValueError):build(self.b,cutoff='2026-10-26T15:30:00')
    def test_changed_sections_cannot_reuse_old_sealed_debate(self):
        sections=build(self.b,cutoff=CUTOFF)
        with tempfile.TemporaryDirectory() as temp:
            destination=Path(temp)/'state/debate/2026-10-26/15-30/result.json'
            seal(destination,dict(source_pair_sha256=digest(self.pair),components_sha256=digest(sections),status='fixture'))
            with patch.object(integration,'CodexResearch',side_effect=AssertionError('must not call')):
                result=integration.execute(self.pair,temp,'2026-10-26','15:30',preflight=True,sections=sections)
                self.assertEqual(result['status'],'fixture')
                changed=copy.deepcopy(sections);changed['macro']['status']='MISSING'
                with self.assertRaisesRegex(ValueError,'components_changed_no_replay'):
                    integration.execute(self.pair,temp,'2026-10-26','15:30',preflight=True,sections=changed)


if __name__=='__main__':unittest.main()
