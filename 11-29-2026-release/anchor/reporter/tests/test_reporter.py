import copy
from datetime import datetime,timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import service
from reporting import DETAIL_BREAK,message
from sender import send
CONFIG=dict(json.loads((ROOT/'config/service.json').read_text()),slots=['10:05','12:30','15:30'])
NOW=datetime.fromisoformat('2026-10-26T10:05:10-04:00')


class ReporterTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.state=Path(self.temp.name)/'state'
    def tearDown(self):self.temp.cleanup()
    def test_before_activation_no_calls(self):
        r=service.tick(datetime.fromisoformat('2026-10-23T10:05:10-04:00'),CONFIG,self.state,lambda *a:self.fail(),lambda *a:self.fail());self.assertIn('OUTSIDE',r['status'])
    def test_holiday_and_weekend_rejected(self):
        for at in ('2026-12-25T10:05:10-05:00','2026-10-24T10:05:10-04:00'):
            self.assertIsNone(service.gate(datetime.fromisoformat(at),CONFIG))
    def test_half_day_afternoon_rejected(self):
        self.assertIsNone(service.gate(datetime.fromisoformat('2026-11-27T15:30:00-05:00'),CONFIG))
    def test_dst_utc_mapping(self):
        self.assertEqual(service.gate(datetime.fromisoformat('2026-11-02T15:05:10+00:00'),CONFIG),'10:05')
        self.assertEqual(service.gate(datetime.fromisoformat('2026-10-26T14:05:10+00:00'),CONFIG),'10:05')
    def test_late_gate_no_replay_or_send(self):
        r=service.tick(datetime.fromisoformat('2026-10-26T10:10:00-04:00'),CONFIG,self.state,lambda *a:self.fail(),lambda *a:self.fail());self.assertIn('OUTSIDE',r['status'])
    def test_each_window_runs_and_only_final_routine_report_sends(self):
        calls=[];sent=[]
        def execute(*args):calls.append(args);return dict(status='ANALYZED',body='report')
        def sender(body):sent.append(body);return dict(status='SENT',message_id=123)
        for slot in CONFIG['slots']:
            at=datetime.fromisoformat('2026-10-26T'+slot+':10-04:00')
            for _ in range(2):service.tick(at,CONFIG,self.state,execute,sender)
        self.assertEqual(len(calls),3);self.assertEqual(len(sent),1)
        self.assertIn('估值｜快照待更新',sent[0])
    def test_polymarket_sends_each_window_with_history_in_final_report(self):
        sent=[]
        def execute(day,slot):
            body=f'ETF 独立研究｜{day} {slot} ET\nPolymarket｜{slot} 结论'+DETAIL_BREAK+'窗口依据'
            return dict(status='ANALYZED',body=body)
        def sender(body):
            sent.append(body)
            return dict(status='SENT',message_id=len(sent))
        for slot in CONFIG['slots']:
            at=datetime.fromisoformat('2026-10-26T'+slot+':10-04:00')
            for _ in range(2):
                service.tick(at,CONFIG,self.state,execute,sender)
        self.assertEqual(len(sent),3)
        self.assertNotIn('日内回顾',sent[1])
        self.assertIn(DETAIL_BREAK,sent[-1])
        self.assertIn('Polymarket 日内回顾\n10:05 ET｜10:05 结论\n12:30 ET｜12:30 结论\n15:30 ET｜15:30 结论',sent[-1])
    def test_uncertain_delivery_never_retried(self):
        sent=[]
        def sender(body):sent.append(body);return dict(status='UNKNOWN',reason='timeout')
        for _ in range(2):service.tick(NOW,CONFIG,self.state,lambda *a:dict(status='ANALYZED',body='report',macro_pressure=True),sender)
        self.assertEqual(len(sent),1)
    def test_crashed_send_becomes_unknown(self):
        db=service.connect(self.state);db.execute("INSERT INTO windows(key,status,body,delivery) VALUES('2026-10-26:10:05','ANALYZED','report','SENDING')");db.commit();db.close()
        service.tick(NOW,CONFIG,self.state,lambda *a:self.fail(),lambda *a:self.fail())
        db=service.connect(self.state);self.assertEqual(db.execute('SELECT delivery FROM windows').fetchone()[0],'UNKNOWN');db.close()
    def test_interrupted_analysis_never_reruns(self):
        db=service.connect(self.state);db.execute("INSERT INTO windows(key,status,delivery) VALUES('2026-10-26:10:05','RUNNING','NOT_READY')");db.commit();db.close();sent=[]
        service.tick(NOW,CONFIG,self.state,lambda *a:self.fail(),lambda b:sent.append(b) or dict(status='SENT',message_id=5))
        self.assertIn('INTERRUPTED_NO_REPLAY',sent[0])
    def test_missed_morning_reported_without_analysis_replay(self):
        calls=[];sent=[];now=datetime.fromisoformat('2026-10-26T12:30:10-04:00')
        service.tick(now,CONFIG,self.state,lambda *a:calls.append(a) or dict(status='ANALYZED',body='noon'),lambda b:sent.append(b) or dict(status='SENT',message_id=9))
        self.assertEqual(calls,[('2026-10-26','12:30')]);self.assertEqual(len(sent),1);self.assertTrue(any('MISSED' in b for b in sent))
    def test_analysis_failure_sends_wait_not_fake_buy(self):
        sent=[];service.tick(NOW,CONFIG,self.state,lambda *a:dict(status='TIMEOUT'),lambda b:sent.append(b) or dict(status='SENT',message_id=1))
        self.assertIn('WAIT',sent[0]);self.assertNotIn('BUY',sent[0])
    def test_incomplete_debate_is_stored_and_delivered_in_morning(self):
        sent=[]
        service.tick(NOW,CONFIG,self.state,
                     lambda *a:dict(status='DEBATE_INCOMPLETE',body='研究未完成'),
                     lambda body:sent.append(body) or dict(status='SENT',message_id=42))
        self.assertEqual(sent,['研究未完成'])
        with service.connect(self.state) as db:
            self.assertEqual(db.execute('SELECT status,delivery FROM windows').fetchone(),('DEBATE_INCOMPLETE','SENT'))
    def test_explicit_rate_limit_only_retry_after_deadline(self):
        db=service.connect(self.state);db.execute("INSERT INTO windows(key,status,body,delivery) VALUES('x','ANALYZED','body','PENDING')");db.commit();sent=[]
        def sender(body):sent.append(body);return dict(status='RETRY',retry_after=60) if len(sent)==1 else dict(status='SENT',message_id=10)
        service.deliver_pending(db,NOW,sender);service.deliver_pending(db,NOW,sender)
        self.assertEqual(len(sent),1)
        from datetime import timedelta
        service.deliver_pending(db,NOW+timedelta(seconds=61),sender);self.assertEqual(len(sent),2);db.close()
    def test_disabled_no_network(self):
        c=dict(CONFIG,enabled=False);self.assertIsNone(service.gate(NOW,c))
    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):service.gate(datetime(2026,10,26,10,5),CONFIG)
    def test_failure_body_has_no_credentials(self):
        from reporting import failure
        self.assertNotIn('token',failure('2026-10-26','10:05','FAILED').lower())
    def test_telegram_permissions_reject_without_network(self):
        p=Path(self.temp.name)/'secrets';p.write_text('{}');p.chmod(0o644)
        self.assertEqual(send(p,'hello')['reason'],'CREDENTIAL_PERMISSIONS')
    def test_template_preserves_model_and_reports_missing_evidence(self):
        pair=json.loads((next(p for p in ROOT.parents if (p/'production').is_dir())/'work/etf-duo-analysis-integration-20261023/verified-supplement/sealed-pair.json').read_text())
        review=json.loads((next(p for p in ROOT.parents if (p/'production').is_dir())/'work/etf-duo-analysis-integration-20261023/verified-supplement/conclusion-review.json').read_text())
        old=copy.deepcopy(pair);body=message('2026-10-26','10:05',pair,review)
        self.assertEqual(old,pair);self.assertIn('增强买入证据不足',body);self.assertLessEqual(len(body.split('\n\n详情｜点开展开\n')[0].splitlines()),4)


if __name__=='__main__':unittest.main()
