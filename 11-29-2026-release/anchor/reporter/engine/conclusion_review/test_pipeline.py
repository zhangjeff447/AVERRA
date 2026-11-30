import copy
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from pipeline import audit_pair, conclusions
from review import digest, review
from test_review import sample


def case():
    a=dict(date='2026-10-22',provider='yahoo',bars={s:[dict(date='2026-10-22',close=100)] for s in ('SMH','QQQ','TQQQ')})
    b=dict(date=a['date'],cutoff='2026-10-22T20:00:00+00:00',macro={},valuations={})
    output_a=dict(symbols={s:dict(vote='BUY_MORE') for s in a['bars']})
    output_b=dict(symbols={s:dict(vote='BUY_LESS',complete=True,missing=[],macro_complete=True,sector_complete=True) for s in a['bars']})
    pair=dict(a=output_a,b=output_b,decision=dict(mode='BUY_NORMAL'),completion_receipts={'A':{},'B':{}})
    return a,b,pair


class PipelineTests(unittest.TestCase):
    def test_cli_boundary_blocks_network_external_write_database_and_shell(self):
        with tempfile.TemporaryDirectory() as folder:
            code = """import sys,socket,sqlite3,subprocess
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from pipeline import install_analysis_boundary
root=Path(sys.argv[2]);own=root/'own';own.mkdir()
install_analysis_boundary(Path(sys.argv[1]).parent,own)
checks=[lambda:socket.socket(),lambda:(root/'forbidden').write_text('x'),lambda:sqlite3.connect(root/'forbidden.sqlite'),lambda:subprocess.run(['true'])]
for check in checks:
 try:check()
 except PermissionError:continue
 raise AssertionError('side effect allowed')
(own/'allowed').write_text('audit only')
print('PASS')
"""
            result=subprocess.run([sys.executable,'-B','-c',code,str(Path(__file__).parent),folder],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout.strip(),'PASS')

    def test_agreement_needs_evidence_from_both_roles(self):
        b=sample();b['analysts'][1]['payload']['claims'][0]['evidence_ids']=[]
        b['analysts'][1]['seal_sha256']=digest(b['analysts'][1]['payload'])
        self.assertEqual(review(b)['claims'][0]['status'],'INSUFFICIENT_EVIDENCE')
    def test_many_shared_sources_do_not_count_as_independent(self):
        b=sample()
        for a in b['analysts']:
            a['payload']['claims'][0]['evidence_ids']=['1','2'];a['seal_sha256']=digest(a['payload'])
        self.assertEqual(review(b)['claims'][0]['status'],'AGREEMENT_WITH_SHARED_EVIDENCE')
    def test_irrelevant_sector_evidence_not_attached_to_qqq_claim(self):
        a,b,p=case();b['semiconductor']=dict(sales_yoy=dict(value=10,provider='sia',source_url='https://www.semiconductors.org/',as_of=a['date'],methodology='sales'))
        bundle,_=conclusions(a,b,p)
        claims=bundle['analysts'][1]['payload']['claims']
        qqq=next(c for c in claims if c['id']=='increase_allocation:QQQ')
        smh=next(c for c in claims if c['id']=='increase_allocation:SMH')
        self.assertFalse(qqq['evidence_ids']);self.assertTrue(smh['evidence_ids'])

    def test_pair_never_mutated(self):
        a,b,p=case();old=copy.deepcopy(p);result=audit_pair(a,b,p)
        self.assertEqual(old,p);self.assertTrue(result['report']['trading_decision_unchanged'])
    def test_b_incomplete_is_unknown_even_if_vote_normal(self):
        a,b,p=case();p['b']['symbols']['SMH'].update(complete=False,vote='BUY_NORMAL',missing=['pe'])
        result=audit_pair(a,b,p)
        row=next(c for c in result['report']['claims'] if c['claim_id']=='increase_allocation:SMH')
        self.assertEqual(row['assessments']['B'],'UNKNOWN');self.assertTrue(result['report']['evidence_requests'])
    def test_repeat_stops_without_upgrading(self):
        a,b,p=case();first=audit_pair(a,b,p);second=audit_pair(a,b,p,first)
        self.assertEqual(second['report']['round_status'],'STOP_NO_NEW_EVIDENCE')
    def test_tampered_previous_report_rejected(self):
        a,b,p=case();first=audit_pair(a,b,p);first['report']['round_status']='PASS'
        with self.assertRaises(ValueError):audit_pair(a,b,p,first)
    def test_extra_price_provider_does_not_make_independent_confirmation(self):
        a,b,p=case();b['leverage']=dict(qqq_volatility=dict(value=.2,provider='nasdaq',source_url='https://api.nasdaq.com/QQQ',as_of=a['date'],methodology='20 day volatility'))
        bundle,_=conclusions(a,b,p);r=review(bundle)
        self.assertTrue(any({'A:prices:QQQ','B:input.leverage.qqq_volatility'} <= set(g) for g in r['source_groups']))
    def test_no_outperformance_inferred_from_votes(self):
        a,b,p=case();r=audit_pair(a,b,p)['report']
        self.assertEqual(next(c for c in r['claims'] if c['claim_id']=='long_term_net_of_tax_DCA_outperformance')['status'],'INSUFFICIENT_EVIDENCE')
    def test_new_record_not_automatic_resolution(self):
        a,b,p=case();first=audit_pair(a,b,p)
        b['macro']=dict(dgs10=dict(value=4,provider='fred',source_url='https://fred.stlouisfed.org/series/DGS10',as_of=a['date'],methodology='daily 10y yield'))
        second=audit_pair(a,b,p,first)
        self.assertTrue(second['report']['added_evidence_keys']);self.assertFalse(second['report']['automatic_resolution'])


if __name__=='__main__':unittest.main()
