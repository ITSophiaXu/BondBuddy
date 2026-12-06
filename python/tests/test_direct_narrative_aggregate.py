"""Reconcile synthetic compound statement ratios through preparation and clean reread."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


class AggregateNarrative(unittest.TestCase):
    issuer = '合成星岚实业有限公司'
    summed = '截至2037年3月末，发行人应收账款余额为3.00万元，其他应收款余额为4.00万元，合计占当期期末流动资产的比例为35.00%。'
    listed = '发行人流动资产主要为货币资金、应收账款和其他应收款，截至2037年3月末，上述三项资产占期末流动资产的比例分别为10.00%、15.00%和20.00%。'

    def job(self, paragraph, title=None, cash='40000', total='250000', *, prefix=(), suffix=()):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        base = Document()
        base.add_paragraph(self.issuer)
        base.add_paragraph('除明确说明外，本募集说明书的财务指标均为合并口径。')
        if title:
            base.add_heading(title,level=2)
        for line in prefix:
            if isinstance(line,tuple):
                base.add_heading(line[1],level=line[0])
            else:
                base.add_paragraph(line)
        anchor = base.add_paragraph(paragraph)
        self.location = f'docx/p/{list(base.element.body).index(anchor._p)}'
        for line in suffix:
            base.add_paragraph(line)
        base.add_paragraph('发行人合并资产负债表')
        base.add_paragraph('单位：万元')
        labels=['货币资金','应收账款','其他应收款','流动资产合计','存货']
        tab=base.add_table(rows=0,cols=2)
        for pair in [('项目','2037年3月末'),*zip(labels,[2,3,4,20,1])]:
            for cell, value in zip(tab.add_row().cells,pair):
                cell.text=str(value)
        book=Workbook()
        ws=book.active
        ws.title='合并资产负债表'
        for row in [['合并资产负债表'],['编制单位：'+self.issuer,'2037年8月末','单位：元'],
                    ['项目','期末余额'],*zip(labels,[cash,50000,25000,total,5000])]:
            ws.append(row)
        inputs=[]
        for filename,role,obj in [('source.docx','historical',base),('evidence.xlsx','financial',book)]:
            path=self.root/filename
            obj.save(path)
            inputs.append(dict(path=filename,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2037-03-31')]
        inputs[0]['source_information']=dict(issuer_name=self.issuer,relation='same_issuer',reporting_periods=before)
        data=dict(input_hash='5'*64,baseline_path='source.docx',baseline_sha256=inputs[0]['sha256'],materials=inputs,
                  knowledge=[],source_reporting_periods=before,target=dict(issuer_name=self.issuer,
                  details=dict(target_reporting_periods=[dict(end='2037-08-31')])))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        self.paths=prepare(self.root)
        read=lambda key:json.loads((self.root/self.paths[key]).read_bytes())
        self.ledger=read('ledger')
        self.plan=read('plan')
        self.items=[x for x in self.ledger['obligations'] if x['location']==self.location]
        self.proved=[x for x in self.items if x['reason']=='current_statement_aggregate_shares']
        self.pending=[x for x in self.items if x.get('unbound_fields')]

    def test_sum_rechecked_and_operands_cannot_be_forged(self):
        self.job(self.summed)
        self.assertEqual(len(self.proved),1)
        item=self.proved[0]
        self.assertIn('30.00%',item['expected'])
        self.assertFalse(any('流动资产' in g['unbound_fields'] for g in self.pending))
        op=next(o for o in self.plan['operations'] if o['obligation_id']==item['id'])
        for addr in ('B5','B6','B7'):
            self.assertTrue(any(r.endswith('/'+addr) for r in op['evidence']))
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','Financial QA',self.plan['operations'])
        self.assertFalse(any(i.get('id')==item['id'] for i in verify(self.root,'clean.docx')['issues']))
        other=Document(self.root/'clean.docx')
        next(p for p in other.paragraphs if p.text==op['new']).text='非本段数据。'
        other.save(self.root/'other.docx')
        self.assertTrue(any(i.get('id')==item['id'] for i in verify(self.root,'other.docx')['issues']))
        item['evidence']=[p for p in item['evidence'] if not p.endswith('/B6')]
        op['evidence']=item['evidence']
        for key,payload in [('ledger',self.ledger),('plan',self.plan)]:
            (self.root/self.paths[key]).write_text(json.dumps(payload),encoding='utf-8')
        self.assertTrue(any(i.get('id')==item['id'] for i in verify(self.root,'clean.docx')['issues']))

    def test_individual_shares_supported_and_unrelated_anchored_amount_survives(self):
        self.job(self.listed.replace('发行人流动资产','发行人的流动资产').replace('，截至','。截至')+'截至2037年3月末，发行人存货余额为1万元。')
        item,=[o for o in self.items if o.get('individual_shares')]
        edits=[o for o in self.plan['operations'] if o['location']==self.location]
        text,=[o['new'] for o in edits if o['kind']=='replace' and o['obligation_id']==item['id']]
        self.assertEqual(text,item['expected'])
        for rate in ('16.00%','20.00%','10.00%'):
            self.assertIn(rate,text)
            self.assertFalse(any(rate in o['new'] for o in edits if o['kind']=='insert_after'))
        self.assertIn('发行人存货余额为1万元',text)
        self.assertEqual(self.proved,[])

    def test_partial_consumption_preserves_the_remaining_aggregate_and_its_witness(self):
        self.job(self.listed.replace('，截至','。截至')+self.summed)
        moved,=[o for o in self.items if o.get('individual_shares')]
        remaining,=self.proved
        self.assertEqual([c['spec']['mode'] for c in moved['individual_shares']],['individual'])
        self.assertEqual([c['spec']['mode'] for c in remaining['aggregate_claims']],['sum'])
        insert,=[o for o in self.plan['operations'] if o['obligation_id']==remaining['id']]
        self.assertEqual(insert['new'],remaining['suggested_insert'])
        self.assertIn('30.00%',insert['new'])
        self.assertNotIn('16.00%',insert['new'])
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan['operations'])
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_one_term_sum_and_unproved_sibling_with_same_denominator(self):
        single='截至2037年3月末，发行人其他应收款余额为4万元，合计占期末流动资产的比例为20.00%。'
        self.job(single+self.listed.replace('15.00%','91.00%'))
        self.assertEqual(len(self.proved),1)
        self.assertIn('10.00%',self.proved[0]['expected'])
        self.assertTrue(any('流动资产' in g['unbound_fields'] for g in self.pending))

    def test_proved_component_ratio_clears_only_its_reason_for_the_same_asset(self):
        separate='截至2037年3月末，发行人受限流动资产为2万元。'
        for paragraph in (self.summed+separate,separate+self.summed):
            with self.subTest(paragraph=paragraph):
                self.job(paragraph)
                self.assertEqual(len(self.proved),1)
                questions=[q for g in self.pending for q in g.get('business_questions',[]) if q['label']=='流动资产']
                self.assertEqual([(q['reason'],q['periods']) for q in questions],[('narrower_measure',['2037-08-31'])])
                self.assertIn('受限流动资产',questions[0]['disclosure'])

    def test_ambiguity_foreign_context_and_missing_operand(self):
        for args in [(self.listed,{'title':'合成泊川有限公司'}),
                     (self.listed.replace('三项','两项'),{}),(self.listed,{'cash':None}),
                     (self.summed,{'total':0}),(self.summed.replace('3.00万元','3.01万元'),{}),
                     (self.summed.replace('发行人','如发行人'),{}),
                     (self.summed.replace('合计占','若合计占'),{})]:
            with self.subTest(args=args):
                self.job(args[0],**args[1])
                self.assertEqual(self.proved,[])
