import hashlib
import json
import unittest
from docx import Document

import test_direct_obligations as fixtures
from bondbuddy_file_authoring.direct_obligations import FinalLocations, prepare
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


class SubsidyDisclosureAnchor(unittest.TestCase):
    setUp=fixtures.DisclosureObligations.setUp

    def subsidy_anchor(self,paragraphs):
        baseline=self.root/'baseline.docx'
        doc=Document(baseline)
        for text in paragraphs:
            doc.add_paragraph(text)
        doc.save(baseline)
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256(baseline.read_bytes()).hexdigest()
        policy=self.root/'knowledge.md'
        policy.write_text('地方国有企业应披露地方政府补贴的金额及占同期净利润的比例。',encoding='utf-8')
        self.data['knowledge'][0]['sha256']=hashlib.sha256(policy.read_bytes()).hexdigest()
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        info=prepare(self.root)
        ops=json.loads((self.root/info['plan']).read_bytes())['operations']
        path=self.root/'accepted.docx'
        apply_protected_edits(baseline,self.root/'tracked.docx',path,'Synthetic QA',ops)
        final=FinalLocations(path,ops)
        return [final.read(o['location']) for o in ops if o['kind']=='insert_after' and '地方政府补贴金额' in o['new']]

    def test_external_issuer_cannot_establish_applicability_or_receive_risk(self):
        external='远江有限公司为地方国有企业，主营业务包括市政基础设施建设。'
        risk='远江有限公司收到政府补助，其持续性存在风险。'
        self.assertEqual(self.subsidy_anchor(['发行人属于民营企业。',external,risk]),[])

    def test_private_status_conflict_cannot_be_overruled_by_one_positive(self):
        self.assertEqual(self.subsidy_anchor(['发行人为地方国有企业，主营业务包括市政基础设施建设。',
                                               '发行人属于民营企业。','公司对地方政府补贴存在持续性风险。']),[])

    def test_conflicting_business_requires_clarification(self):
        self.assertEqual(self.subsidy_anchor(['发行人为地方国有企业，主营业务包括市政基础设施建设。',
                                              '发行人不从事市政基础设施建设。','发行人对地方政府补贴存在持续性风险。']),[])

    def test_established_issuer_anchor_after_other_entity_resets_local_subject(self):
        own='本公司营业外收入中列有政府补助。'
        self.assertEqual(self.subsidy_anchor(['发行人为地方国有企业。','发行人主营业务包括市政基础设施建设。',
                                              '远江有限公司收到政府补助。','其对政府补助的持续性存在风险。',own]),[own])

    def test_income_evidence_precedes_unrelated_risks_containing_bu(self):
        baseline=self.root/'baseline.docx'
        doc=Document(baseline)
        doc.add_paragraph('发行人为地方国有企业，主营业务包括市政基础设施建设。')
        doc.add_paragraph('1、补缴税款的风险')
        anchor='报告期内，发行人营业外收入含与日常活动无关的政府补助。'
        doc.add_paragraph(anchor)
        doc.save(baseline)
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256(baseline.read_bytes()).hexdigest()
        rule='地方国有企业应披露地方政府补贴的金额及占同期净利润的比例。'
        policy=self.root/'knowledge.md'
        policy.write_text(rule,encoding='utf-8')
        self.data['knowledge'][0]['sha256']=hashlib.sha256(policy.read_bytes()).hexdigest()
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        info=prepare(self.root)
        plan=json.loads((self.root/info['plan']).read_bytes())['operations']
        op,=[o for o in plan if '地方政府补贴金额' in o['new']]
        final=self.root/'accepted.docx'
        apply_protected_edits(baseline,self.root/'tracked.docx',final,'Synthetic QA',plan)
        self.assertEqual(FinalLocations(final,plan).read(op['location']),anchor)
        self.assertIn('未能核实',FinalLocations(final,plan).read(op['location'],op))
