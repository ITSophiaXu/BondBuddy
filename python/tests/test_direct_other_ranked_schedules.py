"""Exercise both other-receivable schedules using physical notes, accounts and a changed debtor."""
import hashlib
from copy import deepcopy
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from docx.shared import Inches
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER, grid


class OtherReceivableSchedules(unittest.TestCase):
    def job(self, bad='', existing=False, conflict=False, combo_exception=False, period_rule=False):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=self.root=Path(area.name)
        base=Document()
        topic='其他应收款'
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书的财务数据均为合并口径。')
        def table(title,rows):
            base.add_paragraph(title)
            base.add_paragraph('单位：万元')
            return grid(base,rows)
        period=['2039年6月末','2038年末']
        table('表1-1 发行人合并资产负债表',[['项目',*period],[topic,'92.00','78.00']])
        table('表1-2 最近两年及一期末发行人其他应收款账龄情况',
              [['账龄',*period],['1年以内','50.00','40.00'],['1年以上','50.00','45.00'],
               ['坏账准备金额','8.00','7.00'],['合计','92.00','78.00']])
        base.add_paragraph('发行人的其他应收款款项性质如下：')
        table('表1-3 采用其他组合方法计提坏账准备的其他应收款',
              [['项目',*period],['保证金','20.00','18.00'],['企业往来','30.00','27.00'],['合计','50.00','45.00']])
        if bad=='multi-year':
            combo=base.tables[-1]
            combo.add_column(Inches(1))
            for r,txt in enumerate(('2037年末','17.00','24.00','41.00')):
                combo.cell(r,3).text=txt
        names=['甲方单位','乙方单位','丙方单位','丁方单位','原第五单位']
        old=[['单位名称','款项性质','期末余额','占其他应收款期末余额比例','坏账准备']]
        for size,name in zip([20,15,12,10,8],names):
            old.append([name,'项目款',f'{size}.00',f'{size}.00','1.00'])
        old.append(['合计','—','65.00','65.00','5.00'])
        if existing:
            dates=['2039年9月末','99.00','45.00','144.00']
            if bad=='source-footnote':
                dates[1]='另见说明'
            if bad=='already-correct':
                dates[1:]=['36.00','45.00','81.00']
                for r,(name,amt,pct) in enumerate(zip([*names[:-1],'新第五实业有限公司'],
                            [24,18,12,9,6],[20,15,10,7.5,5]),1):
                    old[r]=[name,'往来款',f'{amt:.2f}',f'{pct:.2f}','1.00']
                old[-1]=['合  计','—','69.00','57.50','5.00']
            combo=base.tables[-1]
            combo.add_column(Inches(1))
            for r,txt in enumerate(dates):
                combo.cell(r,len(combo.columns)-1).text=txt
        stamp='9' if existing else '6'
        table(f'表1-4 截至2039年{stamp}月末发行人主要其他应收款前五大客户构成情况',old)
        note=Document()
        note.add_paragraph(ISSUER+'2039年1-9月财务报表附注')
        note.add_paragraph('一、'+('母公司' if bad=='scope' else '合并')+'财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币万元。'+('除另有指明者外，“期末”指2039年6月31日。' if conflict else ''))
        note.add_paragraph('（一）其他应收款')
        grid(note,[['项目','期末余额','年初余额'],['应收利息','',''],['应收股利','',''],[topic,'108','78'],['合计','108','78']])
        note.add_paragraph('1、其他应收款')
        note.add_paragraph('（1）按账龄披露')
        grid(note,[['账龄','期末数','年初数'],['1年以内','80','40'],['1年以上','40','45'],
                   ['小计','120','85'],['减：坏账准备','12','7'],['合计','108','78']])
        note.add_paragraph('（2）按坏账准备计提方法分类披露其他应收款')
        for title,totals in [('期末数',(30,3,90,9)),('年初数',(35,2,50,5))]:
            a,b,c,d=totals
            if bad in ('equal-class','equal-both') and title=='期末数':
                a,b,c,d=70,7,50,5
            labels=[['类别',title,'','',''],['','账面余额','','坏账准备',''],['','金额','比例（%）','金额','比例（%）']]
            age=['其中：账龄组合',c if bad=='class-age' and title=='期末数' else a,'',
                 d if bad=='class-age' and title=='期末数' else b,'']
            other=['其他组合',c,'',d,'']
            total=['合计',a+c,'',b+d,'']
            if bad=='split-class' and title=='期末数':
                grid(note,[*labels,other,[age[0],'','','','']])
                grid(note,[*labels,['',*age[1:]],total])
            else:
                grid(note,[*labels,age,other,total])
        note.add_paragraph('（3）按信用风险特征组合计提坏账准备的其他应收款')
        note.add_paragraph('1采用账龄分析法计提坏账准备的其他应收款。')
        grid(note,[['账龄','期末数','','','年初数','',''],['','账面余额','','坏账准备','账面余额','','坏账准备'],
                   ['','金额','比例（%）','','金额','比例（%）',''],
                   *[[label,'70' if bad in ('equal-class','equal-both') else '30','',
                      '7' if bad in ('equal-class','equal-both') else '3','35','','2'] for label in ('1年以内','合计')]])
        note.add_paragraph('2采用其他组合方法计提坏账准备的其他应收款')
        combos=[['款项性质','账面余额','预期信用损失率（%）','坏账准备','账面余额','预期信用损失率（%）','坏账准备'],
                ['企业往来','50','10','5','30','10','3'],['保证金','40','10','4','20','10','2'],
                ['合计','90','','8' if bad=='combo-loss' else '9','50','','5']]
        if bad=='reverse-axis':
            combos=[[r[0],*r[4:],*r[1:4]] for r in combos]
        if bad in ('equal-class','equal-both'):
            for row in combos[1:]:
                row[1:4]=row[4:]
            if bad=='equal-class':
                combos[1][1:4],combos[2][1:4]=combos[2][1:4],combos[1][1:4]
        grid(note,combos)
        if combo_exception:
            note.add_paragraph('上表“期末”指2039年9月30日。')
        note.add_paragraph('（4）按欠款方归集的期末余额前五名的其他应收款情况：')
        head=['单位名称','款项性质','期末余额','账龄','占其他应收款期末余额比例（%）','坏账准备']
        current=[[n,'往来款',str(v),'1年以内',rate,'1'] for n,v,rate in
                 zip([*names[:-1],'新第五'],[24,18,12,9,6],['20.00','15.00','10.00','7.50','5.00'])]
        if bad=='rank-rate':
            current[0][4]='21.00'
        grid(note,[head,*current])
        note.add_paragraph()
        self.cont=grid(note,[head,['实业有限公司','','9' if bad=='continuation-value' else '','2年以内','',''],
                             ['合计','—','69','—','57.50','5']])
        book=Workbook();sheet=book.active;sheet.title='合并资产负债表'
        for row in [[sheet.title],['编制单位：'+ISSUER,'2039年9月末','单位：万元'],
                    ['项目','期末余额','年初余额'],[topic,'108','79' if bad=='opening' else '78']]:
            sheet.append(row)
        directory=book.create_sheet('历史往来单位')
        directory.sheet_state='hidden'
        directory.append(['单位名称','历史金额'])
        directory.append(['其他实业有限公司' if bad=='identity' else '新第五实业有限公司','6'])
        mats=[]
        for path,role,obj in [('origin.docx','historical',base),('quarter.docx','notes',note),('book.xlsx','financial',book)]:
            obj.save(root/path)
            mats.append(dict(path=path,role=role,sha256=hashlib.sha256((root/path).read_bytes()).hexdigest()))
        before=[dict(end='2039-06-30',scope='consolidated')]
        targets=[dict(end='2039-09-30',scope='consolidated')]
        if bad=='multi-year':
            before.extend(dict(end=f'{y}-12-31',scope='consolidated') for y in (2037,2036))
            targets.extend(dict(end=f'{y}-12-31',scope='consolidated') for y in (2038,2037))
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='c'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=targets)))
        if period_rule:
            rules=root/'period.md'
            rules.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
            data['knowledge']=[dict(path=rules.name,local_path=rules.name,sha256=hashlib.sha256(rules.read_bytes()).hexdigest())]
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root);self.ops=json.loads((root/paths['plan']).read_bytes())['operations']
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',self.ops)
        self.assertTrue(verify(root,'clean.docx')['ok'])
        return Document(root/'clean.docx')

    def test_existing_targets_compare_each_cell_and_preserve_every_historical_column(self):
        for bad in ('','scope','already-correct'):
            with self.subTest(bad=bad):
                doc=self.job(bad,True);combo,rank=doc.tables[-2:]
                self.assertEqual([[r.cells[c].text for c in (0,1,2)] for r in combo.rows],
                                 [['项目','2039年6月末','2038年末'],['保证金','20.00','18.00'],
                                  ['企业往来','30.00','27.00'],['合计','50.00','45.00']])
                self.assertEqual(combo.cell(0,3).text,'2039年9月末')
                self.assertTrue(any('9月末发行人主要其他应收款' in p.text for p in doc.paragraphs))
                if bad=='already-correct':
                    self.assertEqual([r.cells[3].text for r in combo.rows[1:]],['36.00','45.00','81.00'])
                    self.assertEqual(rank.cell(5,0).text,'新第五实业有限公司')
                    self.assertEqual(rank.cell(6,0).text,'合  计')
                    self.assertFalse(any('未核实' in c.text for row in rank.rows for c in row.cells))
                else:
                    for r,old in ((1,'99.00'),(3,'144.00')):
                        self.assertEqual(combo.cell(r,3).text,f'本期未核实（原2039-09-30列示{old}）')
                    self.assertEqual(combo.cell(2,3).text,'本期未核实（原2039-09-30列示45.00）' if bad else '45.00')
                    self.assertEqual(rank.cell(1,2).text,'本期未核实（原2039-09-30列示20.00）')
                    self.assertEqual(rank.cell(5,0).text,'本期未核实（原2039-09-30列示原第五单位）')
                    self.assertEqual(rank.cell(5,1).text,'本期未核实（原2039-09-30列示项目款）')
                    self.assertEqual(rank.cell(6,0).text,'合计')
                    self.assertEqual(rank.cell(6,1).text,'—')
                    self.assertEqual(rank.cell(1,0).text,'本期未核实（原2039-09-30列示甲方单位）' if bad else '甲方单位')
                    rank.cell(5,0).text='原第五单位'
                    doc.save(self.root/'silent.docx')
                    self.assertFalse(verify(self.root,'silent.docx')['ok'])

    def test_classification_aging_disagreement_blocks_rollforward_and_flags_existing_amounts(self):
        combo=self.job('class-age').tables[-2]
        self.assertEqual(combo.cell(0,1).text,'2039年6月末')
        self.assertEqual(combo.cell(3,1).text,'50.00')
        combo=self.job('class-age',True).tables[-2]
        self.assertEqual(combo.cell(2,3).text,'本期未核实（原2039-09-30列示45.00）')

    def test_equal_totals_split_classification_and_multi_year_comparatives(self):
        for case,expected in [('equal-class',['27.00','18.00','45.00']),('equal-both',['18.00','27.00','45.00']),
                              ('split-class',['36.00','45.00','81.00']),('multi-year',['36.00','45.00','81.00'])]:
            with self.subTest(case=case):
                combo=self.job(case).tables[-2]
                self.assertEqual([row.cells[1].text for row in combo.rows],['2039年9月末',*expected])
                if case=='multi-year':
                    self.assertEqual([row.cells[3].text for row in combo.rows],['2037年末','17.00','24.00','41.00'])
        combo=self.job('multi-year',True).tables[-2]
        self.assertEqual([row.cells[3].text for row in combo.rows],['2037年末','17.00','24.00','41.00'])
        self.assertEqual(combo.cell(1,4).text,'本期未核实（原2039-09-30列示99.00）')

    def test_existing_unverified_text_and_numeric_edit_require_exact_rebuilt_authority(self):
        doc=self.job('source-footnote',True)
        self.assertEqual(doc.tables[-2].cell(1,3).text,'本期未核实（原2039-09-30列示另见说明）')
        for suffix in ('列示另见说明）','列示20.00）','列示原第五单位）'):
            with self.subTest(suffix=suffix):
                forged=deepcopy(self.ops)
                op=next(o for o in forged if o.get('field_binding',{}).get('kind')=='other_receivable_cell'
                        and o['new'].endswith(suffix))
                op['new']=op['field_binding']['new']='擅改内容'
                with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
                    apply_protected_edits(self.root/'origin.docx',self.root/'bad-marked.docx',self.root/'bad-clean.docx','QA',forged)

    def test_net_combinations_and_comparative_survive_physical_readback(self):
        for case in ('','reverse-axis'):
            with self.subTest(case=case):
                combo=self.job(case).tables[-2]
                self.assertEqual([r.cells[1].text for r in combo.rows],['2039年9月末','36.00','45.00','81.00'])
                self.assertEqual([r.cells[2].text for r in combo.rows[1:]],['18.00','27.00','45.00'])

    def test_undated_gross_and_loss_follow_the_calendar_of_the_selected_classification(self):
        for existing in (False,True):
            with self.subTest(existing=existing):
                doc=self.job('reverse-axis',existing=existing,conflict=True)
                combo=doc.tables[-2]
                self.assertEqual([r.cells[1].text for r in combo.rows],['2039年6月末','20.00','30.00','50.00'])
                if existing:
                    self.assertIn('未核实',combo.cell(1,3).text)
                claim=next(p.text for p in doc.paragraphs if '逐项扣除' in p.text)
                self.assertIn('保证金360,000.00元',claim)
                self.assertIn('企业往来450,000.00元',claim)
                self.assertIn('合计810,000.00元',claim)
                self.assertIn('2039年6月31日',claim)
                self.assertIn('待核实',claim)
        doc=self.job('reverse-axis',conflict=True,combo_exception=True)
        self.assertEqual([r.cells[1].text for r in doc.tables[-2].rows],['2039年9月末','36.00','45.00','81.00'])

    def test_calendar_of_the_ranked_balance_also_governs_full_identity_share_and_allowance(self):
        for existing in (False,True):
            with self.subTest(existing=existing):
                doc=self.job(existing=existing,conflict=True)
                rank=doc.tables[-1]
                if existing:
                    self.assertIn('未核实',rank.cell(5,2).text)
                else:
                    self.assertEqual(rank.cell(5,0).text,'原第五单位')
                    self.assertEqual(rank.cell(5,4).text,'1.00')
                disclosure=next(p.text for p in doc.paragraphs if '前五名欠款方' in p.text)
                for term in ('新第五实业有限公司','60,000.00元','5.00%','坏账准备10,000.00元','6月31日','待核实'):
                    self.assertIn(term,disclosure)
                self.assertIn(disclosure,[i.get('disclosure') for i in verify(self.root,'clean.docx')['pending']])

    def test_generic_period_notice_does_not_repeat_the_unjoined_physical_name(self):
        doc=self.job(conflict=True,period_rule=True)
        texts=[p.text for p in doc.paragraphs]
        self.assertTrue(any('新第五实业有限公司（往来款）余额60,000.00元' in t for t in texts))
        generic=[t for t in texts if t.startswith(('本段附注数据的期间说明','本表分项期间说明'))]
        self.assertTrue(any('1年以内' in t for t in generic))
        self.assertFalse(any('／新第五 ' in t or '／新第五／' in t for t in generic))

    def test_ranked_debtor_change_and_independent_identity_survive_physical_readback(self):
        doc=self.job();rank=doc.tables[-1]
        self.assertEqual([c.text for c in rank.rows[-2].cells],['新第五实业有限公司','往来款','6.00','5.00','1.00'])
        self.assertEqual([c.text for c in rank.rows[-1].cells[2:]],['69.00','57.50','5.00'])
        self.assertTrue(any('9月末发行人主要其他应收款' in p.text for p in doc.paragraphs))
        op=next(o for o in self.ops if o['new']=='新第五实业有限公司')
        self.assertTrue(any('#xlsx/' in r and r.endswith('/A2') for r in op['evidence']))
        forged=deepcopy(self.ops)
        changed=next(o for o in forged if o['location']==op['location'])
        changed['new']=changed['field_binding']['new']='错误同额实业有限公司'
        with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
            apply_protected_edits(self.root/'origin.docx',self.root/'bad-marked.docx',self.root/'bad-clean.docx','QA',forged)
        doc.tables[-1].cell(5,0).text='错误同额实业有限公司'
        doc.save(self.root/'tampered.docx')
        self.assertFalse(verify(self.root,'tampered.docx')['ok'])

    def test_identity_collision_and_nonblank_continuation_do_not_replace_ranked_rows(self):
        for bad in ('identity','continuation-value','rank-rate'):
            with self.subTest(bad=bad):
                doc=self.job(bad)
                self.assertEqual(doc.tables[-1].cell(5,0).text,'原第五单位')
                self.assertTrue(any('6月末发行人主要其他应收款' in p.text for p in doc.paragraphs))

    def test_inconsistent_gross_allowance_wrong_scope_or_opening_keeps_comparatives(self):
        for bad in ('combo-loss','scope','opening'):
            with self.subTest(bad=bad):
                doc=self.job(bad)
                self.assertEqual(doc.tables[-2].cell(0,1).text,'2039年6月末')
                self.assertEqual(doc.tables[-2].cell(1,1).text,'20.00')
