import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import stock_debate as debate
from stock_debate_data import CLAIMS, digest, kit_evidence, seal, evaluation_groups
from stock_debate_model import CodexResearch
from stock_debate_witnesses import book_quality, collect_c


def answer(ids=(), judge=False, requests=()):
    rows = [dict(claim=k,stance='SUPPORTED' if ids else 'UNRESOLVED',evidence_ids=list(ids),reason='封存资料支持复核') for k in CLAIMS]
    value = dict(claims=rows,summary='证据仍有局限')
    if judge:
        value['plain_headline']='关键信息仍待确认'
        for row in rows: row['plain_reason']='封存资料支持复核'
    if not judge:
        value['requests'] = list(requests)
    return value


class DebateTests(unittest.TestCase):
    def test_schema_exact_four_claims(self):
        schema = debate.response_schema()
        self.assertEqual(schema['properties']['claims']['items']['properties']['claim']['enum'],list(CLAIMS))
        bad = answer()
        bad['claims'][0]['claim'] = CLAIMS[1]
        with self.assertRaisesRegex(ValueError,'CLAIMS'):
            debate.validate(bad,{})

    def test_fabricated_id_invalidates_stock(self):
        with self.assertRaisesRegex(ValueError,'UNKNOWN_EVIDENCE_ID'):
            debate.validate(answer(['invented']),{})

    def test_c_alone_cannot_determine_any_claim(self):
        result = debate.enforce_judge(answer(['C:x'],True),{'C:x':dict(role='C')})
        self.assertTrue(all(r['stance']=='UNRESOLVED' for r in result['claims']))

    def test_d_alone_cannot_decide_drawdown(self):
        result = debate.enforce_judge(answer(['D:x'],True),{'D:x':dict(role='D')})
        self.assertEqual(result['claims'][2]['stance'],'UNRESOLVED')

    def test_combined_c_d_cannot_replace_independent_risk(self):
        result = debate.enforce_judge(answer(['D:x','C:x'],True),{'D:x':dict(role='D'),'C:x':dict(role='C')})
        self.assertEqual(result['claims'][2]['stance'],'UNRESOLVED')

    def test_risk_with_independent_evidence_can_be_supported(self):
        result = debate.enforce_judge(answer(['D:x','A:x'],True),{'D:x':dict(role='D'),'A:x':dict(role='A')})
        self.assertEqual(result['claims'][2]['stance'],'SUPPORTED')

    def test_no_citations_cannot_be_asserted(self):
        value = answer()
        value['claims'][0]['stance']='SUPPORTED'
        self.assertEqual(debate.validate(value,{})['claims'][0]['stance'],'UNRESOLVED')

    def test_missing_or_tampered_kit_is_optional(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)/'kit.json'
            self.assertEqual(kit_evidence(p,'2026-11-18',['ABC'],datetime.now(timezone.utc))[0],{})
            p.write_text(json.dumps(dict(payload={},sha256='fake')))
            self.assertIn('MISMATCH',kit_evidence(p,'2026-11-18',['ABC'],datetime.now(timezone.utc))[1])

    def test_kit_risk_only_and_no_direction(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)/'kit.json'
            payload = dict(schema='averra-stock-kit-risk/1',as_of='2026-11-18',sealed_at='2026-11-18T21:00:00+00:00',
                stocks=dict(ABC=dict(view='ELEVATED',kit_vol_ratio=1.5,realized_ratio=1.1,q05_20d=-.1,drawdown_from_1y_high=-.2,expected_return=1)))
            seal(p,payload)
            result,error = kit_evidence(p,'2026-11-18',['ABC'],datetime(2026,11,18,22,tzinfo=timezone.utc))
            self.assertIsNone(error)
            self.assertNotIn('expected_return',result['ABC']['facts'])
            self.assertEqual(kit_evidence(p,'2026-11-17',['ABC'],datetime.now(timezone.utc))[0],{})

    def test_witness_questions_answered_once_and_initials_independent(self):
        calls = []
        def model(role,phase,context,schema,deadline):
            calls.append((role,phase,context))
            request = [dict(source_id='AGENT_D',question='风险证据？')] if phase=='initial' else []
            return answer([],role=='JUDGE',request)
        item = dict(ticker='ABC',day='2026-11-18',evidence=[dict(id='A:x',role='A',facts={}),dict(id='B:x',role='B',facts={})])
        result=debate.debate_stock(item,dict(status='NO_MATCHING_CONTRACT',evidence=[]),None,model,1e12)
        self.assertEqual(len(calls),5)
        self.assertEqual(len(result['witness_answers']),1)
        self.assertEqual([r['id'] for r in calls[0][2]['evidence']],['A:x'])
        self.assertEqual([r['id'] for r in calls[1][2]['evidence']],['B:x'])
        self.assertEqual(calls[2][2]['answers'],calls[3][2]['answers'])

    def test_no_question_means_three_calls(self):
        model = Mock(side_effect=lambda role,phase,*args:answer([],role=='JUDGE'))
        item=dict(ticker='ABC',day='2026-11-18',evidence=[])
        result=debate.debate_stock(item,dict(status='NO_MATCHING_CONTRACT',evidence=[]),None,model,1e12)
        self.assertEqual(model.call_count,3)
        self.assertEqual(result['status'],'COMPLETE')

    def test_past_event_cannot_claim_upcoming_risk(self):
        model=Mock(side_effect=lambda role,phase,*args:answer([] if role=='A' else ['B:x'],role=='JUDGE'))
        item=dict(ticker='ABC',day='2026-11-18',evidence=[dict(id='B:x',role='B',facts=dict(events=[dict(date='2026-11-10')]))])
        result=debate.debate_stock(item,dict(status='NO_MATCHING_CONTRACT',evidence=[]),None,model,1e12)
        self.assertEqual(result['judgment']['claims'][3]['stance'],'UNRESOLVED')

    def test_login_must_be_chatgpt(self):
        for output in ('not logged in','Logged in using an API key'):
            with patch('stock_debate_model.subprocess.run',return_value=Mock(returncode=0,stdout=output,stderr='')), patch('stock_debate_model.subprocess.Popen') as process:
                with self.assertRaisesRegex(RuntimeError,'chatgpt_login'):
                    CodexResearch('/tmp/unused')
                process.assert_not_called()

    def test_model_call_limit_and_prompt_limit(self):
        with patch('stock_debate_model.subprocess.run',return_value=Mock(returncode=0,stdout='Logged in using ChatGPT',stderr='')):
            with tempfile.TemporaryDirectory() as temp:
                model=CodexResearch(temp,max_calls=0)
                with self.assertRaisesRegex(RuntimeError,'call_budget'):
                    model('A','initial',{},debate.response_schema(),1e12)
                model=CodexResearch(Path(temp)/'second')
                with patch('stock_debate_model.subprocess.Popen') as process:
                    with self.assertRaisesRegex(ValueError,'context_budget'):
                        model('A','initial',dict(huge='a'*40001),debate.response_schema(),1e12)
                    process.assert_not_called()

    def test_timeout_kills_model_process(self):
        with patch('stock_debate_model.subprocess.run',return_value=Mock(returncode=0,stdout='Logged in using ChatGPT',stderr='')):
            with tempfile.TemporaryDirectory() as temp:
                model=CodexResearch(temp)
                proc=Mock(pid=123)
                proc.communicate.side_effect=[subprocess.TimeoutExpired('codex',1),('', '')]
                with patch('stock_debate_model.subprocess.Popen',return_value=proc),patch('stock_debate_model.os.killpg') as kill:
                    with self.assertRaisesRegex(TimeoutError,'model_timeout'):
                        model('A','initial',{},debate.response_schema(),1e12)
                    kill.assert_called_once()
                self.assertEqual(model.receipts[0]['status'],'TIMEOUT')

    def test_append_only_results(self):
        with tempfile.TemporaryDirectory() as temp, debate.initialize(Path(temp)/'debate.db') as db:
            debate.record_result(db,'2026-11-18',dict(ticker='ABC',status='INCOMPLETE',reason='test'),[])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE debate_results SET payload='{}'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM debate_results')

    def test_quality_rejects_stale_and_thin_books(self):
        now=datetime(2026,11,18,21,tzinfo=timezone.utc)
        book=dict(observed_at='2026-11-18T20:59:45+00:00',fetched_at=now.isoformat(),spread=.02,bid_size_shares=150,ask_size_shares=150)
        self.assertIsNone(book_quality(book,now))
        book['bid_size_shares']=5
        self.assertEqual(book_quality(book,now),'INSUFFICIENT_DEPTH')
        book['observed_at']='2026-11-18T20:00:00+00:00'
        self.assertEqual(book_quality(book,now),'STALE_OR_INVALID_TIME')

    def test_new_step_failure_never_changes_summary(self):
        with tempfile.TemporaryDirectory() as temp, patch('stock_debate.subprocess.Popen',side_effect=OSError('no child')):
            root=Path(temp);(root/'data').mkdir()
            result=dict(status='COMPLETE',message_id=7)
            debate.launch_after_summary(root,result,datetime(2026,11,18,21,40,tzinfo=timezone.utc))
            self.assertEqual(result,dict(status='COMPLETE',message_id=7))

    def test_after_deadline_launch_is_quiet(self):
        with patch('stock_debate.subprocess.Popen') as process:
            debate.launch_after_summary(Path('/unused'),dict(status='COMPLETE'),datetime(2026,11,18,22,8,tzinfo=timezone.utc))
            process.assert_not_called()

    def test_render_retains_all_four_topics_and_failure(self):
        item=dict(ticker='ABC',status='COMPLETE',judgment=answer([],True),final=dict(A=answer(),B=answer()),c_status='NO_MATCHING_CONTRACT',d_view='UNAVAILABLE')
        text=debate.render('2026-11-18',[item,dict(ticker='DEF',status='INCOMPLETE',reason='TimeoutError:research_model_timeout')])
        for term in ('入场','基本面','回撤','事件','没有可用合约','复核尚未完成','blockquote expandable'):
            self.assertIn(term,text)
        self.assertLess(len(text),3900)

    def test_public_contract_missing_and_failures_are_explicit(self):
        with patch('stock_debate_witnesses.api.list_events',return_value=[]):
            self.assertEqual(collect_c({'ABC':'Example Company'},1e12)['ABC']['status'],'NO_MATCHING_CONTRACT')
        with patch('stock_debate_witnesses.api.list_events',side_effect=TimeoutError('provider timeout')):
            result=collect_c({'ABC':'Example Company'},1e12)['ABC']
            self.assertEqual(result['status'],'QUALITY_UNVERIFIED')
            self.assertIn('TimeoutError',result['reasons'][0])

    def test_public_events_must_be_directly_relevant(self):
        with patch('stock_debate_witnesses.api.list_events',return_value=[dict(title='Federal Reserve rate decision',slug='fed')]), \
             patch('stock_debate_witnesses.api.event_markets') as markets:
            result=collect_c({'ABC':'Example Company'},1e12)
            markets.assert_not_called()
            self.assertEqual(result['ABC']['evidence'],[])

    def test_tick_login_failure_is_report_only_and_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data').mkdir()
            (root/'stock_debate_manifest.json').write_text(json.dumps(dict(files={})))
            with sqlite3.connect(root/'data/shadow_daily_state.db') as db:
                db.execute('CREATE TABLE shadow_daily_runs(trading_date TEXT,state TEXT,telegram_status TEXT)')
                db.execute("INSERT INTO shadow_daily_runs VALUES('2026-11-18','COMPLETE','SENT')")
            sender=Mock()
            now=datetime(2026,11,18,21,40,tzinfo=timezone.utc)
            with patch('stock_debate.saved_inputs',return_value=[]), \
                 patch('stock_debate.time.time',return_value=now.timestamp()):
                model=Mock(side_effect=RuntimeError('existing_chatgpt_login_required_no_api_key_fallback'))
                collector=Mock()
                result=debate.tick(root,now,model_factory=model,c_collector=collector,d_collector=collector,sender=sender)
                self.assertIn('chatgpt_login',result['errors'][0])
                collector.assert_not_called()
                sender.assert_called_once()
                result=debate.tick(root,now,model_factory=model,sender=sender)
                self.assertEqual(result['status'],'DEBATE_ALREADY_CLAIMED')
                self.assertEqual(model.call_count,1)

    def test_timeout_stock_does_not_block_other_stocks(self):
        item=dict(ticker='ABC',day='2026-11-18',evidence=[])
        model=Mock(side_effect=TimeoutError('research_model_timeout'))
        with self.assertRaisesRegex(TimeoutError,'model_timeout'):
            debate.debate_stock(item,dict(status='NO_MATCHING_CONTRACT',evidence=[]),None,model,1e12)
        result=dict(ticker='ABC',status='INCOMPLETE',reason='TimeoutError:research_model_timeout')
        self.assertIn('复核尚未完成',debate.render('2026-11-18',[result]))

    def test_evaluation_uses_verified_cohorts_and_maturity_gate(self):
        from shadow_evaluation import stats
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'debate.db'
            with debate.initialize(path) as db:
                item=dict(ticker='ABC',status='COMPLETE',judgment=answer([],True),final=dict(A=answer(),B=answer()),c_status='NO_MATCHING_CONTRACT',d_view='UNAVAILABLE')
                debate.record_result(db,'2026-11-18',item,[])
            rows=[dict(trading_date='2026-11-18',ticker='ABC',horizon=20,return_pct=-3,excess_spy_pct=-4,excess_qqq_pct=-2,mae_pct=-8,mfe_pct=1)]
            result=evaluation_groups(path,rows,'2027-01-01',lambda r:stats(r,20))
            group=result['horizons']['20']['DRAWDOWN_RISK_ELEVATED']['UNRESOLVED']
            self.assertEqual(group['independent_scan_dates'],1)
            self.assertEqual(group['status'],'INSUFFICIENT_HISTORY')
            self.assertEqual(group['mae_pct']['mean'],-8)

    def test_missing_kit_interpreter_does_not_block_ab(self):
        from stock_debate_witnesses import collect_d
        with tempfile.TemporaryDirectory() as temp, patch('stock_debate_witnesses.subprocess.Popen',side_effect=FileNotFoundError()):
            rows,error=collect_d(temp,'2026-11-18',['ABC'],1e12)
            self.assertEqual(rows,{})
            self.assertEqual(error,'KIT_PROCESS_UNAVAILABLE:FileNotFoundError')

    def test_telegram_unknown_send_is_never_replayed(self):
        with tempfile.TemporaryDirectory() as temp, debate.initialize(Path(temp)/'debate.db') as db, \
             patch('stock_agent.load_env'), patch.dict('os.environ',{'STOCK_TELEGRAM_BOT_TOKEN':'fake','STOCK_TELEGRAM_CHAT_ID':'fake'}), \
             patch('stock_agent.request_json',side_effect=TimeoutError()) as request:
            debate.send(db,'2026-11-18','test',Path(temp))
            self.assertEqual(json.loads(db.execute('SELECT payload FROM debate_delivery_receipts').fetchone()[0])['status'],'UNKNOWN')
            with self.assertRaises(sqlite3.IntegrityError):
                debate.send(db,'2026-11-18','test',Path(temp))
            self.assertEqual(request.call_count,1)

    def test_both_witnesses_failing_still_allows_ab_and_judge(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'data').mkdir()
            (root/'stock_debate_manifest.json').write_text(json.dumps(dict(files={})))
            with sqlite3.connect(root/'data/shadow_daily_state.db') as db:
                db.execute('CREATE TABLE shadow_daily_runs(trading_date TEXT,state TEXT,telegram_status TEXT)')
                db.execute("INSERT INTO shadow_daily_runs VALUES('2026-11-18','COMPLETE','SENT')")
            with sqlite3.connect(root/'data/market_data.db') as db:
                db.execute('CREATE TABLE securities(ticker TEXT,company_name TEXT)')
            model=Mock(side_effect=lambda role,phase,*args:answer([],role=='JUDGE'))
            model.receipts=[]
            sender=Mock()
            now=datetime(2026,11,18,21,40,tzinfo=timezone.utc)
            with patch('stock_debate.saved_inputs',return_value=[dict(ticker='ABC',day='2026-11-18',evidence=[])]), \
                 patch('stock_debate.time.time',return_value=now.timestamp()):
                result=debate.tick(root,now,model_factory=Mock(return_value=model),
                    c_collector=Mock(side_effect=RuntimeError('bad C')),d_collector=Mock(side_effect=RuntimeError('bad D')),sender=sender)
            self.assertEqual(result['stocks'],1)
            self.assertEqual(model.call_count,3)
            sender.assert_called_once()
            self.assertIn('KIT_UNAVAILABLE',result['errors'][0])


if __name__=='__main__':
    unittest.main()
