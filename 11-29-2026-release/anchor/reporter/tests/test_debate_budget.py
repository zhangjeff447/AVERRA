"""The mandatory peer review and final judge fit within the existing budget."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'research'))
from debate import model_evidence,peer_arguments,seed,run,CLAIMS
from sources import EvidenceClient
from ledger import digest
from unittest.mock import patch
import subprocess
import model


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.pair=json.loads((ROOT/'engine/state/analysis/2026-10-27/10-05/sealed-pair.json').read_text())
    def test_symbol_references_keep_full_evidence_and_reduce_duplicates(self):
        old=copy.deepcopy(self.pair);records,own=seed(self.pair)
        b=own['B'];self.assertNotIn('values',b['symbols']['QQQ'])
        self.assertEqual(b['symbols']['TQQQ']['evidence_id'],'initial:B:QQQ')
        record=next(e for e in records if e['id']=='initial:B:QQQ')
        facts=json.loads(record['excerpt']);self.assertIn('values',facts);self.assertIn('provenance',facts)
        projected,=model_evidence([record])
        self.assertEqual(projected['facts'],facts)
        self.assertNotIn('raw_sha256',projected)
        self.assertIn('raw_sha256',record)
        self.assertNotIn('excerpt',projected)
        self.assertNotIn('raw_path',record['excerpt'])
        self.assertLess(len(json.dumps(own['B'])),len(json.dumps(self.pair['b']))*.65)
        self.assertEqual(self.pair,old)
    def test_peer_packet_keeps_claim_reasons_without_repeating_archive(self):
        output=dict(claims=[dict(id='QQQ_PRICE_VALID',reason='带日期的收盘价',evidence_ids=['initial:A:QQQ'])],
                    summary='日期已复核',requests=[dict(source_id='QQQ_INDEPENDENT_PRICES')],
                    revisions=[dict(claim_id='QQQ_PRICE_VALID',reason='仍采用原证据')])
        original=copy.deepcopy(output)
        self.assertEqual(peer_arguments(output),dict(claims=output['claims'],summary=output['summary']))
        self.assertEqual(output,original)
    def test_optional_revision_cannot_starve_judge(self):
        class Clock:
            value=0
            def __call__(self):return self.value
        clock=Clock();model_calls=[]
        class Model:
            call_seconds=45
            calls=0
            receipts=[]
            def __call__(self,role,phase,context,schema,deadline):
                self.calls+=1;model_calls.append((role,phase))
                if role in ('A','JUDGE'):clock.value+=40
                if role=='JUDGE':return dict(findings=[dict(claim_id=c,verdict='UNRESOLVED',favored_role='NEITHER',evidence_ids=[],reason='fixture',remaining_uncertainty='fixture') for c in CLAIMS],summary='fixture')
                return dict(role=role,phase=phase,claims=[dict(id=c,stance='UNRESOLVED',evidence_ids=[],reason='fixture') for c in CLAIMS],
                    requests=[dict(claim_id='QQQ_PRICE_VALID',source_id='QQQ_INDEPENDENT_PRICES' if phase=='initial' else 'SMH_INDEPENDENT_PRICES',question='fixture')],
                    revisions=[dict(claim_id=c,previous_stance='UNRESOLVED',new_stance='UNRESOLVED',evidence_ids=[],reason='fixture') for c in CLAIMS] if phase=='revise' else [],summary='fixture')
        class Client:
            timeout=6;requests=0;failures=[]
            seen=set()
            def retrieve(self,source_id,**kw):
                if source_id in self.seen:return None
                self.seen.add(source_id);self.requests+=1;clock.value+=6
                return dict(id='retrieved:'+source_id,source_id=source_id,kind='independent_price_history',scope=['QQQ'],as_of='UNVERIFIED',raw_sha256='a'*64,origin_id=source_id)
        with tempfile.TemporaryDirectory() as temp:
            r=run(self.pair,Path(temp)/'run',Model(),day='2026-10-27',max_rounds=2,wall_seconds=155,client=Client(),clock=clock)
        self.assertEqual(r['stop_reason'],'RESERVED_FOR_ADJUDICATION')
        self.assertEqual(r['rounds'],2);self.assertIsNotNone(r['adjudication'])
        self.assertEqual(len(model_calls),5);self.assertLessEqual(clock.value,155)
    def test_incomplete_timeout_remains_failure_with_safe_reason(self):
        class Model:
            calls=0;receipts=[]
            def __call__(self,*args):self.calls+=1;raise TimeoutError('research_model_timeout')
        with tempfile.TemporaryDirectory() as temp:
            client=EvidenceClient('2026-10-27',Path(temp)/'sources',fetch=lambda url:self.fail('no network'))
            result=run(self.pair,Path(temp)/'run',Model(),day='2026-10-27',client=client)
        self.assertEqual(result['status'],'DEBATE_INCOMPLETE');self.assertIsNone(result['adjudication'])
        self.assertEqual(result['error_code'],'research_model_timeout')
    def test_timed_out_model_keeps_phase_and_duration_receipt(self):
        class Process:
            pid=999999
            calls=0
            def communicate(self,*args,**kwargs):
                self.calls+=1
                if self.calls==1:raise subprocess.TimeoutExpired('fixture',1)
                return ('','')
        login=subprocess.CompletedProcess([],0,'','Logged in using ChatGPT')
        with tempfile.TemporaryDirectory() as temp,patch.object(model.subprocess,'run',return_value=login),patch.object(model.subprocess,'Popen',return_value=Process()),patch.object(model.os,'killpg'):
            m=model.CodexResearch(temp)
            with self.assertRaisesRegex(TimeoutError,'research_model_timeout'):
                m('B','revise',{}, {},model.time.time()+20)
            self.assertEqual(len(m.receipts),1)
            self.assertEqual(m.receipts[0]['status'],'TIMEOUT')
            self.assertEqual(m.receipts[0]['phase'],'revise')
            self.assertGreaterEqual(m.receipts[0]['elapsed_seconds'],0)


if __name__=='__main__':unittest.main()
