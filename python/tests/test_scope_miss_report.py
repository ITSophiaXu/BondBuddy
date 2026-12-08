import unittest
from bondbuddy_file_authoring.scope_miss_report import scope_miss_report
class ScopeMissTests(unittest.TestCase):
 def test_companion_preserves_official_count_and_does_not_exclude_financial_misses(self):
  frozen=[{'id':'f','topic':'financial_data'},{'id':'g','topic':'guarantee'},{'id':'i','topic':'industry'},{'id':'unknown'}]
  verdicts=[{'id':r['id'],'missed':True} for r in frozen]
  data={'materials':[],'target':{'details':{}},'requirements':[]}
  r=scope_miss_report(frozen,verdicts,data)
  self.assertEqual((r['original_A1'],r['candidate_scope_A1']),(4,2))
  self.assertEqual({e['id'] for e in r['excluded']},{'g','i'});self.assertEqual(r['unresolved_topic_ids'],['unknown'])
  self.assertFalse(r['official_score_changed']);self.assertEqual(r['exemption_status'],'pending_Lei_1882')
  data['materials']=[{'role':'guarantee'}];data['target']['details']['other_information']='请更新行业统计'
  r=scope_miss_report(frozen,verdicts,data)
  self.assertEqual(r['candidate_scope_A1'],4);self.assertEqual(r['excluded'],[])

 def test_unknown_broad_material_does_not_establish_absence(self):
  r=scope_miss_report([{"id":"g","topic":"guarantee"}],[{"id":"g","missed":True}],{"materials":[{"role":"other"}],"target":{"details":{}},"requirements":[]})
  self.assertEqual(r["candidate_scope_A1"],1);self.assertEqual(r["excluded"],[]);self.assertEqual(r["unresolved_topic_ids"],["g"])
