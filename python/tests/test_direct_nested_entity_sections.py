"""Verify whose balance a paragraph describes after a nested legal-person section ends."""
import json
import unittest

from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
import test_direct_narrative_closure as fixtures


class NestedEntitySections(unittest.TestCase):
    setUp = fixtures.NarrativeClosure.setUp
    job = fixtures.NarrativeClosure.job
    issuer = fixtures.NarrativeClosure.issuer
    material = fixtures.NarrativeClosure.material
    statement = staticmethod(fixtures.NarrativeClosure.statement)

    def test_return_to_parent_after_child_and_return_to_issuer_after_top_level_peer(self):
        source='截至2030年6月末，合并短期借款余额为20万元。'
        outline=[(2,'蓝天投资有限公司'),(3,'云江能源有限公司'),(4,'项目概况'),
                 (None,source+'子级情况。'),(3,'财务情况'),(None,source+'上级情况。'),
                 (2,'发行人经营情况'),(None,source+'本节情况。')]
        self.job([s for _,s in outline],[self.statement([['短期借款',20,30]])])
        doc=Document(self.root/'baseline.docx')
        locations={}
        for para,(level,text) in zip(doc.paragraphs[1:],outline):
            self.assertEqual(para.text,text)
            if level:para.style=f'Heading {level}'
            locations[text]='docx/p/'+str(list(doc.element.body).index(para._p))
        doc.save(self.root/'baseline.docx')
        digest=self.material('baseline.docx','historical')['sha256']
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=digest
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        paths=prepare(self.root)
        read=lambda key:json.loads((self.root/paths[key]).read_bytes())
        plan=read('plan')['operations']
        groups=read('groups')['groups']
        self.assertFalse(any(op['location']==locations[source+'上级情况。'] for op in plan),
                         'The outer company must not borrow the issuer balance when its child heading closes.')
        for suffix,entity in [('子级情况。','云江能源有限公司'),('上级情况。','蓝天投资有限公司')]:
            loc=locations[source+suffix]
            self.assertFalse(any(op['location']==loc for op in plan))
            group,=(g for g in groups if g['location']==loc and g.get('business_questions'))
            question,=group['business_questions']
            self.assertIn(entity,question['subject'])
            self.assertIn('baseline.docx#'+locations[entity],question['evidence'])
        self.assertTrue(any(op['location']==locations[source+'本节情况。'] and '30万元' in op['new'] for op in plan))
        operations=[*plan,*[dict(kind='insert_after',location=g['location'],old=g['old'],new=g['suggested_insert'],
                                obligation_id=g['id'],evidence=g['evidence']) for g in groups]]
        apply_protected_edits(self.root/'baseline.docx',self.root/'track.docx',self.root/'clean.docx','Synthetic QA',operations)
        (self.root/'approved.json').write_text(json.dumps({'operations':operations}),encoding='utf-8')
        result=verify(self.root,'clean.docx','approved.json')
        self.assertTrue(result['ok'],result['issues'])
        self.assertEqual({q['location'] for q in result['pending'] if q['action']=='business_confirmation'},
                         {locations[source+'上级情况。'],locations[source+'子级情况。']})
