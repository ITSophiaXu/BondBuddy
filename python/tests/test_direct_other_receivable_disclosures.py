import hashlib
import json
import unittest

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
import test_direct_component_share as fixtures
from test_direct_component_share import ISSUER, grid


class OtherReceivableDetails(unittest.TestCase):
    setUp=fixtures.ComponentShare.setUp

    def job(self, *, party='澄川管理局', actor='管理局', current='1200000', band='700000', old_band='50.00',
            debtor_subject='发行人', scope='合并', same_source_detail=False, aged=True, age_label='1年以内（含1年）'):
        baseline=Document()
        baseline.add_paragraph(ISSUER)
        baseline.add_paragraph('本募集说明书中财务数据均为合并口径。')
        self.split=(f'非经营性往来款须单独列报。截至2038年6月末，{debtor_subject}对{party}的其他应收款包括'
                    '10.00万元的非经营性款项和35.00万元的经营性款项，其余债务人均为经营性款项。上述分类沿用原段定义。')
        self.age=(f'截至2038年6月末，发行人其他应收款余额为89.00万元，1年以内的其他应收款为{old_band}万元，'
                  f'5年以上其他应收款为40.00万元，主要为往来款。截至报告期末，{actor}对发行人的其他应收款回款分别为7.00万元和3.00万元。'
                  '未来回款存在不确定性。')
        baseline.add_paragraph(self.split)
        if aged:
            baseline.add_paragraph(self.age)
        baseline.add_paragraph('表2-1 发行人合并资产负债表')
        baseline.add_paragraph('单位：万元')
        grid(baseline,[['项目','2038年6月末'],['其他应收款','89.00']])
        baseline.add_paragraph('表2-2 最近两年及一期末发行人其他应收款账龄情况')
        baseline.add_paragraph('单位：万元')
        grid(baseline,[['账龄','2038年6月末'],['1年以内','50.00'],['5年以上','40.00'],['坏账准备金额','1.00'],['合计','89.00']])
        note=Document()
        note.add_paragraph(ISSUER+'2038年1-9月财务报表附注')
        note.add_paragraph('六、'+scope+'财务报表主要项目注释')
        note.add_paragraph('“期末”指2038年6月31日，金额单位为人民币元。')
        note.add_paragraph('（六）其他应收款')
        grid(note,[['项目','期末余额','年初余额'],['应收利息','',''],['其他应收款',current,'1000000'],['合计',current,'1000000']])
        note.add_paragraph('1、其他应收款')
        note.add_paragraph('（1）按账龄披露')
        self.t=grid(note,[['账龄','期末数','年初数'],[age_label,band,'800000'],['5年以上','510000','210000'],
                          ['小计','1210000','1010000'],['减：坏账准备','10000','10000'],['合计',current,'1000000']])
        if same_source_detail:
            note.add_paragraph('（2）其他应收款经营性分类情况')
            grid(note,[['单位名称','经营性款项','非经营性款项'],[party,'320000','200000']])
        book=Workbook()
        sheet=book.active
        sheet.title='合并资产负债表'
        for r in [[sheet.title],['编制单位：'+ISSUER,'2038年9月末','单位：元'],['项目','期末余额','年初余额'],
                  ['其他应收款','1200000','1000000']]:
            sheet.append(r)
        mats=[]
        for n,role,obj in [('base.docx','historical',baseline),('notes.docx','notes',note),('book.xlsx','audit',book)]:
            p=self.root/n
            obj.save(p)
            mats.append(dict(path=n,role=role,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        before=[dict(end='2038-06-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(input_hash='c'*64,baseline_path='base.docx',baseline_sha256=mats[0]['sha256'],materials=mats,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                    dict(end='2038-09-30',scope='consolidated')])))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(self.root)
        self.items=json.loads((self.root/files['ledger']).read_bytes())['obligations']
        self.plan=json.loads((self.root/files['plan']).read_bytes())['operations']
        return {i['other_receivable_detail']['kind']:i for i in self.items if i.get('other_receivable_detail')}

    def test_scoped_business_gaps_and_documented_amounts_remain_separate(self):
        proved=self.job()
        self.assertEqual(set(proved),{'debtor_classification','aging_collections'})
        split,age=(proved[k] for k in ('debtor_classification','aging_collections'))
        self.assertIn('120.00万元',split['suggested_insert'])
        self.assertIn('澄川管理局',split['documentary_gaps'][0]['label'])
        self.assertIn('经营性',split['documentary_gaps'][0]['label'])
        self.assertIn('70.00万元',age['suggested_insert'])
        self.assertIn('51.00万元',age['suggested_insert'])
        self.assertIn('管理局',age['documentary_gaps'][0]['label'])
        self.assertIn('实际回款',age['documentary_gaps'][0]['label'])
        self.assertTrue(all(not i.get('business_questions') for i in self.items if i['location'] in [split['location'],age['location']]))
        for r in (1,2,3,4,5):
            self.assertIn(f'notes.docx#docx/t/{self.t}/{r}/1',age['evidence'])
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan)
        d=Document(self.root/'clean.docx')
        self.assertIn(self.split,[p.text for p in d.paragraphs])
        updated=self.age.replace('2038年6月末','2038年9月末').replace('89.00','120.00').replace('50.00','70.00').replace('40.00','51.00')
        qualified='按截至2038年6月末的原披露，'
        updated=updated.replace('主要为往来款',qualified+'主要为往来款').replace('截至报告期末',qualified+'截至报告期末')
        self.assertIn(updated,[p.text for p in d.paragraphs])
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        p=next(p for p in d.paragraphs if p.text==age['suggested_insert'])
        p.text=p.text.replace('51.00万元','50.00万元')
        d.save(self.root/'changed.docx')
        self.assertFalse(verify(self.root,'changed.docx')['ok'])

    def test_incomplete_or_contradictory_evidence_retains_generic_review(self):
        for changes in (dict(current='1100000'),dict(band='700001'),dict(old_band='49.99'),dict(scope='母公司'),
                        dict(age_label='1年以内（含2年）')):
            with self.subTest(changes=changes):
                self.assertNotIn('aging_collections',self.job(**changes))
        for changes in (dict(debtor_subject='发行人子公司'),dict(same_source_detail=True)):
            with self.subTest(changes=changes):
                self.assertNotIn('debtor_classification',self.job(aged=False,**changes))
