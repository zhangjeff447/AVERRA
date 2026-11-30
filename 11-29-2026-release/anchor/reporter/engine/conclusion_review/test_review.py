import copy
import unittest
from review import digest, review


def sample():
    evidence = [dict(id=str(i), upstream_id='origin'+str(i), content_sha256=str(i)*64,
                     source_url='https://example.org/'+str(i), as_of='2026-10-23', methodology='fixture') for i in (1,2)]
    analysts=[]
    for role, i in [('A','1'),('B','2')]:
        p=dict(claims=[dict(id='claim', assessment='SUPPORT', evidence_ids=[i], limitations=['synthetic'])])
        analysts.append(dict(role=role,payload=p,seal_sha256=digest(p)))
    return dict(analysts=analysts,evidence=evidence)


class ReviewTests(unittest.TestCase):
    def test_agreement_never_becomes_verified_truth(self):
        self.assertEqual(review(sample())['claims'][0]['status'],'AGREEMENT_REQUIRES_INDEPENDENT_VERIFICATION')
    def test_same_upstream_different_sites_counts_once(self):
        b=sample();b['evidence'][1]['upstream_id']='origin1'
        self.assertEqual(review(b)['claims'][0]['status'],'AGREEMENT_WITH_SHARED_EVIDENCE')
    def test_same_content_different_providers_counts_once(self):
        b=sample();b['evidence'][1]['content_sha256']='1'*64
        self.assertEqual(len(review(b)['source_groups']),1)
    def test_transitive_duplicates(self):
        b=sample();b['evidence'].append(dict(b['evidence'][0],id='3',upstream_id='origin2'))
        self.assertEqual(len(review(b)['source_groups']),1)
    def test_disagreement_retained(self):
        b=sample();a=b['analysts'][1];a['payload']['claims'][0]['assessment']='REFUTE';a['seal_sha256']=digest(a['payload'])
        self.assertEqual(review(b)['claims'][0]['status'],'UNRESOLVED_DISAGREEMENT')
    def test_missing_origin_not_independent(self):
        b=sample();del b['evidence'][1]['upstream_id']
        self.assertEqual(review(b)['claims'][0]['status'],'INSUFFICIENT_EVIDENCE')
    def test_tampered_seal_rejected(self):
        b=sample();b['analysts'][0]['payload']['claims'][0]['assessment']='REFUTE'
        with self.assertRaises(ValueError):review(b)
    def test_repetition_is_not_progress(self):
        b=sample();b['previous_content_sha256']=['1'*64,'2'*64]
        self.assertFalse(review(b)['new_material_present'])
    def test_new_artifact_is_not_proof(self):
        b=sample();b['previous_content_sha256']=['1'*64]
        self.assertTrue(review(b)['new_material_present']);self.assertIn('REQUIRES',review(b)['claims'][0]['status'])
    def test_input_unchanged(self):
        b=sample();before=copy.deepcopy(b);review(b);self.assertEqual(b,before)
    def test_unknown_reference_rejected(self):
        b=sample();b['evidence']=[]
        with self.assertRaises(ValueError):review(b)


if __name__=='__main__':unittest.main()
