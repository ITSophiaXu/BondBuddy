import hashlib
import json
import unittest

from docx import Document
from openpyxl import load_workbook

import test_direct_income_schedules as fixture
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits


RULE='地方国有企业应披露地方政府补贴金额及占同期净利润的比例。其他收益如含非地方政府补贴项目，按附注明细区分。'


class OtherIncomeComposition(unittest.TestCase):
    def job(self,*,rule=RULE,detail='个税手续费',owner='发行人',clash=False,compare=5,grant='稳岗补贴',
            qualifier='',body='发行人本期盈利情况受经营成本影响。',already=None,comparison_basis=None,
            note_period='2031年1-9月'):
        source=fixture.IncomeSchedules()
        source.setUp()
        self.addCleanup(source.doCleanups)
        source.build(clash=clash,note_prior=compare,note_period=note_period)
        root=source.root
        base=Document(root/'base.docx')
        base.tables[0].cell(3,0).text='其他收益'
        base.add_paragraph('发行人为地方国有企业，主营业务包括市政基础设施建设。')
        base.add_paragraph('五、盈利分析',style='Heading 2')
        base.add_paragraph(body)
        if already:
            base.add_paragraph(already)
        base.save(root/'base.docx')
        note=Document(root/'note.docx')
        note.paragraphs[-1].text='（三）其他收益'
        note.tables[0].cell(1,0).text=detail
        note.tables[0].cell(2,0).text=grant
        if qualifier:
            note.paragraphs[-1].insert_paragraph_before(qualifier)
        note.save(root/'note.docx')
        workbook=load_workbook(root/'quarter.xlsx')
        workbook.active.cell(6,1).value='其他收益' if owner=='发行人' else '担保人其他收益'
        if comparison_basis:
            workbook.active.insert_rows(4)
            for col,value in enumerate(('报表口径','合并',comparison_basis),1):
                workbook.active.cell(4,col).value=value
        workbook.save(root/'quarter.xlsx')
        workbook.close()
        data=json.loads((root/'input.json').read_bytes())
        (root/'rule.md').write_text(rule,encoding='utf-8')
        digest=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
        for material in data['materials']:
            material['sha256']=digest(root/material['path'])
        data['baseline_sha256']=data['materials'][0]['sha256']
        data['knowledge']=[dict(path='rule.md',local_path='rule.md',sha256=digest(root/'rule.md'))]
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        out=prepare(root)
        ledger=json.loads((root/out['ledger']).read_bytes())['obligations']
        plan=json.loads((root/out['plan']).read_bytes())['operations']
        return root,out,[o for o in ledger if o['kind']=='other_income_composition'],plan

    def test_bound_rule_and_two_statement_periods_prove_current_components(self):
        root,out,items,plan=self.job()
        item,=items
        op,=[o for o in plan if o['obligation_id']==item['id']]
        self.assertIn('个税手续费20,000.00元',op['new'])
        self.assertIn('稳岗补贴40,000.00元',op['new'])
        self.assertIn('60,000.00元',op['new'])
        self.assertNotIn('地方财政拨付',op['new'])
        self.assertIn('note.docx#docx/t/',item['amount_cells']['个税手续费'][0])
        self.assertTrue(any(ref.startswith('quarter.xlsx#xlsx/') for ref in op['evidence']))
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',plan)['status'],'passed')
        self.assertFalse(any(q.get('id')==item['id'] for q in verify(root,clean)['issues']))
        # A mutually consistent ledger, proposal and Word edit cannot replace the original note evidence.
        wrong=op['new'].replace('20,000.00','25,000.00')
        op['new']=wrong
        (root/out['plan']).write_text(json.dumps(dict(operations=plan)),encoding='utf-8')
        saved=json.loads((root/out['ledger']).read_bytes())
        next(o for o in saved['obligations'] if o['id']==item['id'])['expected']=wrong
        (root/out['ledger']).write_text(json.dumps(saved),encoding='utf-8')
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        self.assertIn(item['id'],[q.get('id') for q in verify(root,clean)['issues']])

    def test_rule_owner_both_periods_and_non_subsidy_component_are_required(self):
        for kwargs in (dict(rule=RULE.split('。')[0]+'。'),dict(rule=RULE.replace('按附注','不按附注')),
                       dict(rule=RULE.replace('如含','不含')),dict(clash=True),dict(compare=7),dict(owner='担保人'),
                       dict(detail='地方政府补贴'),dict(qualifier='本表为管理层预测数据。'),
                       dict(body='担保人盈利情况取决于其经营成本。')):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.job(**kwargs)[2],[])

    def test_explicit_central_grant_is_distinguished_by_the_same_admitted_rule(self):
        _,_,items,plan=self.job(detail='中央财政补助',grant='市财政局补贴')
        item,=items
        op,=[o for o in plan if o['obligation_id']==item['id']]
        self.assertIn('中央财政补助20,000.00元',op['new'])

    def test_an_existing_current_breakdown_in_the_issuers_analysis_is_not_duplicated(self):
        text='2031年1-9月，发行人合并其他收益为6.00万元，其中稳岗补贴为4.00万元、个税手续费为2.00万元。'
        _,_,items,plan=self.job(already=text)
        item,=items
        self.assertEqual((item['status'],item['old']),('unchanged',text))
        self.assertFalse(any(o['obligation_id']==item['id'] for o in plan))

    def test_conflicting_note_does_not_assign_the_breakdown_to_the_primary_period(self):
        wrong='2031年1-9月，发行人合并其他收益为6.00万元，其中稳岗补贴为4.00万元、个税手续费为2.00万元。'
        for existing in (None,wrong):
            with self.subTest(existing=existing):
                root,out,items,plan=self.job(note_period='2031年1-6月',already=existing)
                item,=items
                op,=[o for o in plan if o['obligation_id']==item['id']]
                first,*rest=op['new'].split('。')
                self.assertIn('2031年1-9月',first)
                self.assertIn('60,000.00元',first)
                self.assertNotIn('个税手续费',first)
                for term in ('个税手续费20,000.00元','稳岗补贴40,000.00元','2031年1-6月','待核实'):
                    self.assertIn(term,'。'.join(rest))
                if existing:
                    self.assertEqual(op['old'],existing)
                self.assertEqual(item['gap_summary'],op['new'])
                apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',plan)
                self.assertIn(op['new'],[p.get('disclosure') for p in verify(root,'clean.docx')['pending']])
                saved=json.loads((root/out['ledger']).read_bytes())
                next(o for o in saved['obligations'] if o['id']==item['id'])['gap_summary']='虚假的期间说明'
                (root/out['ledger']).write_text(json.dumps(saved),encoding='utf-8')
                self.assertIn(item['id'],[q.get('id') for q in verify(root,'clean.docx')['issues']])

    def test_existing_disclosure_embedded_in_a_profit_paragraph_is_not_added_again(self):
        body='发行人本期盈利情况如下。2031年1-9月，发行人合并其他收益为6.00万元，其中包括稳岗补贴为4.00万元、个税手续费为2.00万元。盈利能力有所改善。'
        _,_,items,plan=self.job(already=body)
        item,=items
        self.assertEqual((item['status'],item['old']),('unchanged',body))
        self.assertFalse(any(o['obligation_id']==item['id'] for o in plan))

    def test_explicit_non_local_components_keep_the_disclosed_label(self):
        for label in ('个人所得税手续费返还（非政府补助）','非政府补助收益','中央财政拨付的政府补助'):
            with self.subTest(label=label):
                _,_,items,plan=self.job(detail=label)
                item,=items
                op,=[o for o in plan if o['obligation_id']==item['id']]
                self.assertIn(label.replace('（','(').replace('）',')')+'20,000.00元',
                              op['new'].replace('（','(').replace('）',')'))

    def test_comparative_column_requires_the_same_scope_and_actual_basis(self):
        for description in ('母公司','管理层预测','美元'):
            with self.subTest(description=description):
                self.assertEqual(self.job(comparison_basis=description)[2],[])
        _,_,items,_=self.job(comparison_basis='合并')
        item,=items
        self.assertIn('quarter.xlsx#xlsx/%E5%90%88%E5%B9%B6%E5%88%A9%E6%B6%A6%E8%A1%A8/C4',item['evidence'])
