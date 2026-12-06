import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from test_direct_component_share import ISSUER,grid


class IntangiblePeriod(unittest.TestCase):
    def job(self,conflict=True,*,dated_cost=False,category=False,mutate=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        base=Document()
        for line in (ISSUER,'本募集说明书的财务数据均为合并口径。','表1-1 发行人合并资产负债表','单位：元'):
            base.add_paragraph(line)
        grid(base,[['项目','2037年6月末','2036年末'],['无形资产','85.00','80.00'],['资产总计','400.00','380.00']])
        base.add_paragraph('表1-2 发行人无形资产明细')
        base.add_paragraph('单位：元')
        classes=['其中：软件','土地使用权']
        headings=['一、原价合计','二、累计摊销额合计','三、减值准备金额合计','四、账面价值合计']
        old=[['105.00','65.00','40.00'],['20.00','20.00',''],['','',''],['85.00','45.00','40.00']]
        prior=[['100.00','60.00','40.00'],['20.00','20.00',''],['','',''],['80.00','40.00','40.00']]
        new=[['120.00','70.00','50.00'],['25.00','25.00',''],['','',''],['95.00','45.00','50.00']]
        if category:
            for record in (old,prior,new):
                record[1][2]='0.00'
        original=[['项目','2037年6月末','2036年末']]
        note=Document()
        for line in (ISSUER+'2037年1-9月财务报表附注','五、合并财务报表项目附注','除特别说明外，金额单位为人民币元。'):
            note.add_paragraph(line)
        if conflict:
            note.add_paragraph('下列项目附注中，“期末”指2037年6月31日数据。')
        note.add_paragraph('（一）无形资产')
        header=['项目','年初余额','本年增加','本年减少','期末余额']
        all_rows=[]
        for n,head in enumerate(headings):
            section=[]
            for idx,name in enumerate([head,*classes]):
                original.append([name,old[n][idx],prior[n][idx]])
                section.append([name,prior[n][idx],'','',new[n][idx]])
            if dated_cost and n==0:
                grid(note,[header,*section])
                note.add_paragraph('上表“期末”指2037年9月30日。')
            else:
                all_rows.extend(section)
        grid(note,[header,*all_rows])
        grid(base,original)
        if category:
            base.add_paragraph('截至2037年6月末，发行人无形资产中土地使用权账面价值为40.00元，占总资产的10.00%。')
            base.add_paragraph('截至2037年6月末，发行人的无形资产主要由软件和土地使用权构成，其中土地使用权占全部无形资产的47.06%。')
            base.add_paragraph('截至2037年6月末，发行人无形资产中土地使用权账面价值为40.00元，其中划拨地账面价值为10.00元，占总资产的2.50%。')
            base.add_paragraph('表1-3 截至2037年6月末发行人无形资产中土地使用权明细')
            grid(base,[['宗地','评估公允价值（元）'],['甲宗地','12.00']])
        book=Workbook(); sheet=book.active; sheet.title='合并资产负债表'
        for row in ([sheet.title],['编制单位：'+ISSUER,'2037年9月末','单位：元'],['项目','期末余额','年初余额'],['无形资产',95,80],['资产总计',500,380]):
            sheet.append(row)
        if mutate:
            mutate(base,note,sheet)
        mats=[]
        for file,role,obj in [('origin.docx','historical',base),('quarter.docx','notes',note),('book.xlsx','financial',book)]:
            path=root/file; obj.save(path)
            mats.append(dict(path=file,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2037-06-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        rule=root/'method.md'
        rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
        data=dict(materials=mats,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],input_hash='4'*64,
                  knowledge=[dict(local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(
                      target_reporting_periods=[dict(end='2037-09-30',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        bundle=prepare(root)
        ops=json.loads((root/bundle['plan']).read_bytes())['operations']
        decisions=[]
        reviews={}
        for group in json.loads((root/bundle['groups']).read_bytes())['groups']:
            receipt=dict(obligation_id=group['id'],evidence=group['evidence'])
            if group['allowed_actions']==['unresolved']:
                decisions.append(dict(receipt,action='unresolved',reason=group['reason']))
            elif group.get('business_questions'):
                self.assertEqual(group['allowed_actions'],['retain','unresolved'])
                decisions.append(dict(receipt,action='retain',reason=group['suggested_retain']))
                reviews[group['id']]=group
            else:
                action,suggestion=next((action,key) for action,key in [('insert_after','suggested_insert'),('replace','suggested_replace')]
                                       if action in group['allowed_actions'] and group.get(key))
                ops.append(dict(receipt,kind=action,location=group['location'],old=group['old'],new=group[suggestion]))
        (root/'decisions.json').write_text(json.dumps(dict(operations=ops,decisions=decisions)),encoding='utf-8')
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',ops)
        if reviews:
            self.assertEqual(verify_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',ops)['status'],'passed')
        checked=verify(root,'clean.docx','decisions.json')
        self.assertTrue(checked['ok'],checked['issues'])
        clean=Document(root/'clean.docx')
        texts=[p.text for p in clean.paragraphs]
        for ident,group in reviews.items():
            pending=[q for q in checked['pending'] if q['id']==ident and q['action']=='business_confirmation']
            self.assertEqual({q['disclosure'] for q in pending},{q['disclosure'] for q in group['business_questions']})
            self.assertIn(group['old'],texts)
            self.assertFalse(any(op['obligation_id']==ident for op in ops))
            for q in pending:
                self.assertEqual(q['location'],group['location'])
                self.assertIn('origin.docx#'+group['location'],q['evidence'])
                self.assertFalse(any(q['disclosure'] in s for s in texts))
        self.ops=ops
        return clean,checked['pending']

    def assert_category_date(self, mutate, expected):
        doc, _ = self.job(category=True, mutate=mutate)
        paragraphs = [p.text for p in doc.paragraphs]
        self.assertEqual(any('2037年9月30日，发行人合并口径无形资产中土地使用权账面价值为50.00元' in s
                             for s in paragraphs), expected)
        self.assertEqual(any('2037年9月末' in s and '52.63%' in s for s in paragraphs), expected)

    def test_chapter_basis_applies_to_the_named_classification(self):
        for declaration, expected in (
            ('本章无形资产分类数据不得用于认定各分类金额的期末归属。', False),
            ('计量政策：下列无形资产分类按评估公允价值列示。', False),
            ('披露范围：以下分类表仅列示部分项目。', False),
            ('本节各分类表均按母公司本部单体数据列示。', False),
            ('本章各分类表的期末余额均为2037年8月31日；不使用九月末数据。', False),
            ('本章存货分类表仅列示部分项目。无形资产分类完整。', True),
            ('本章存货分类表采用母公司口径。无形资产分类完整。', True),
            ('本章存货分类完整。本章无形资产分类表采用母公司口径。', False),
            ('本章存货分类表仅列示部分项目；本章各分类表不得用于认定期末归属。', False),
            ('本章各项分类表不使用公允价值，一律按账面价值列示。', True),
        ):
            with self.subTest(declaration=declaration):
                def qualify(base, note, sheet):
                    next(p for p in note.paragraphs if '金额单位' in p.text).insert_paragraph_before(declaration)
                self.assert_category_date(qualify, expected)

    def test_table_measurement_policy_respects_explicit_negation(self):
        for line, expected in (
            ('上表不使用公允价值，按账面价值列示。', True),
            ('上表不使用公允价值，改按评估值列示。', False),
            ('上表分类不得用于认定期末归属。', False),
        ):
            with self.subTest(line=line):
                self.assert_category_date(lambda base, note, sheet: note.add_paragraph(line), expected)

    def test_book_basis_and_the_basis_excluded_by_a_declaration_are_distinct(self):
        declarations = (
            ('本表所列金额不代表账面余额。', False),
            ('本表并非不使用公允价值。', False),
            ('本表采用评估价值，不代表账面净值。', False),
            ('本表所列不是公允价值，按账面余额列示。', True),
            ('本表不得按公允价值计量，一律按账面价值列示。', True),
        )
        for line, expected in declarations:
            with self.subTest(line=line):
                self.assert_category_date(lambda base, note, sheet: note.add_paragraph('注：' + line), expected)

        def chapter_disclaims_book_amounts(base, note, sheet):
            anchor = next(p for p in note.paragraphs if '金额单位' in p.text)
            anchor.insert_paragraph_before('本章无形资产分类表所列金额不反映账面价值。')
        self.assert_category_date(chapter_disclaims_book_amounts, False)

    def test_caveating_the_date_cannot_make_a_nonbook_measure_a_carrying_value(self):
        declarations = (
            ('本表所列金额不代表账面余额。', False),
            ('本表并非不使用公允价值。', False),
            ('本表不得用于认定报告期归属。', True),
        )
        for line, permits_book_amount in declarations:
            with self.subTest(line=line):
                doc, pending = self.job(category=True, mutate=lambda b, n, s: n.add_paragraph('注：' + line))
                paragraphs = [p.text for p in doc.paragraphs]
                notices = [p['disclosure'] for p in pending if p.get('disclosure')]
                for texts in (paragraphs, notices):
                    for claim in ('土地使用权账面价值为50.00元', '土地使用权期末账面价值50.00元',
                                  '期末账面价值中，土地使用权为50.00元'):
                        self.assertEqual(any(claim in text for text in texts), permits_book_amount, claim)
                self.assertTrue(any('土地使用权账面价值为40.00元' in p for p in paragraphs))

    def test_disclosed_movements_must_reconcile_to_both_ends_of_each_class(self):
        for label, flows, expected in (
            ('each printed row closes', [('20','0'),('10','0'),('10','0')], True),
            ('total and land disagree', [('30','0'),('10','0'),('20','0')], False),
            ('matched total masks opposite member differences', [('20','0'),('15','0'),('5','0')], False),
            ('one unprinted reduction can explain differences', [('25','5'),('15',''),('10','0')], True),
            ('unprinted reduction would have to be negative', [('20','0'),('5',''),('15','')], False),
            ('member movements exceed a closed subtotal', [('20','0'),('15','5'),('15','5')], False),
            ('fractions below a cent cannot be monetary flows', [('20.001','0.001'),('10','0'),('10','0')], False),
        ):
            with self.subTest(label=label):
                def disclose(base, note, sheet):
                    table = note.tables[0]
                    for row, (increase, decrease) in enumerate(flows, 1):
                        table.cell(row, 2).text = increase
                        table.cell(row, 3).text = decrease
                self.assert_category_date(disclose, expected)

    def test_explicit_blank_legend_only_defines_the_stated_columns(self):
        for legend, report_all, expected in (
            ('上表空白表示零。', False, False),
            ('上表空白表示零。', True, True),
            ('上表空白的期末余额表示零。', False, True),
        ):
            with self.subTest(legend=legend, report_all=report_all):
                def declare(base, note, sheet):
                    table = note.tables[0]
                    if report_all:
                        from decimal import Decimal
                        # The opening history prints 0.00 for land amortization.
                        table.cell(6,1).text = ''
                        for row in table.rows[1:]:
                            delta = Decimal(row.cells[4].text or 0) - Decimal(row.cells[1].text or 0)
                            if delta:
                                row.cells[2 if delta > 0 else 3].text = str(abs(delta))
                    note.add_paragraph(legend)
                self.assert_category_date(declare, expected)

    def test_only_consolidated_chapters_supply_the_unique_classification(self):
        for chapter, expected in (
            ('六、母公司财务报表项目附注', True),
            ('六、合并财务报表项目附注', False),
            (None, False),
        ):
            with self.subTest(chapter=chapter):
                def repeat_item(base, note, sheet):
                    rows = [[c.text for c in row.cells] for row in note.tables[0].rows]
                    if chapter:
                        note.add_paragraph(chapter)
                        note.add_paragraph('除特别说明外，金额单位为人民币元。')
                    note.add_paragraph('（二）无形资产')
                    grid(note, rows)
                self.assert_category_date(repeat_item, expected)

    def test_blank_amounts_take_the_periods_of_their_signed_operands(self):
        doc,pending=self.job()
        table=doc.tables[1]
        self.assertEqual(doc.tables[0].cell(1,1).text,'95.00')
        for r in (6,7,8,9):
            self.assertEqual(table.cell(r,1).text,'本期未核实（原2037-06-30列示空白）')
            self.assertEqual(table.cell(r,2).text,'')
        visible=[p.text for p in doc.paragraphs]
        for label in ('土地使用权累计摊销','减值准备合计','软件减值准备','土地使用权减值准备'):
            disclosure,=[s for s in visible if label in s and '暂算' in s]
            self.assertIn('0.00元',disclosure)
            self.assertIn('2037年6月31日',disclosure)
            self.assertTrue(any(g.get('disclosure')==disclosure for g in pending))

    def test_same_period_valid_computation_remains_available(self):
        doc,_=self.job(conflict=False)
        for r in (6,7,8,9):
            self.assertEqual(doc.tables[1].cell(r,1).text,'0.00')

    def test_a_dated_cost_page_does_not_date_an_amortization_operand_on_the_next_page(self):
        doc,_=self.job(dated_cost=True)
        table=doc.tables[1]
        self.assertEqual(table.cell(3,1).text,'50.00')
        self.assertEqual(table.cell(9,1).text,'本期未核实（原2037-06-30列示空白）')

    def test_a_missing_amortization_is_expanded_only_for_the_asset_that_uses_it(self):
        from decimal import Decimal
        from bondbuddy_file_authoring.direct_closed_intangibles import close_rows
        values={('cost','total'):100,('cost','甲'):60,('cost','乙'):40,
                ('depreciation','total'):15,('depreciation','甲'):10,('depreciation','乙'):None,
                ('net','total'):80,('net','甲'):45,('net','乙'):35,
                ('impairment','total'):None,('impairment','甲'):None,('impairment','乙'):None}
        deps={}
        solved=close_rows({k:Decimal(n) if n is not None else None for k,n in values.items()},Decimal(80),deps)
        self.assertEqual(solved['impairment','甲'],5)
        self.assertEqual(solved['depreciation','乙'],5)
        self.assertEqual(deps['impairment','甲'],{('cost','甲'),('depreciation','甲'),('net','甲')})
        self.assertEqual(deps['impairment','乙'],{('cost','乙'),('depreciation','甲'),('depreciation','total'),('net','乙')})

    def test_complete_comparative_classes_date_only_their_physical_carrying_values(self):
        doc,pending=self.job(category=True)
        paragraphs=[p.text for p in doc.paragraphs]
        self.assertTrue(any('2037年9月30日，发行人合并口径无形资产中土地使用权账面价值为50.00元' in s and '10.00%' in s for s in paragraphs),paragraphs)
        self.assertTrue(any('2037年9月末' in s and '52.63%' in s for s in paragraphs))
        self.assertTrue(any('2037年9月末' in s and '50.00元' in s and '按截至2037年6月末的原披露，其中划拨地' in s for s in paragraphs))
        self.assertIn('表1-3 截至2037年6月末发行人无形资产中土地使用权明细',paragraphs)
        self.assertEqual(doc.tables[2].cell(1,1).text,'12.00')
        self.assertFalse(any('土地使用权期末账面价值50.00元' in p.get('disclosure','') and '待核实' in p['disclosure'] for p in pending))
        child=[p for p in pending if p.get('label')=='无形资产中划拨地账面价值']
        self.assertEqual({p['reason'] for p in child},{'current_field_unverified','same_period_ratio_inputs_unverified'})
        self.assertFalse(any('无形资产／土地使用权 50.00元' in p.get('disclosure','') for p in pending if p['location'] in ('docx/p/8','docx/p/10')))

    def test_ambiguous_or_incomplete_carrying_controls_keep_the_category_date_open(self):
        def incorrect_opening(base,note,book):
            base.tables[1].cell(11,2).text='39.99'
        def coarse(base,note,book):
            note.tables[0].cell(1,1).text='100'
        def incorrect_other_cost(base,note,book):
            note.tables[0].cell(2,4).text='70.01'
        def changed_basis(base,note,book):
            note.add_paragraph('上表仅含部分项目。')
        def partial_chapter(base,note,book):
            next(p for p in note.paragraphs if '金额单位' in p.text).insert_paragraph_before('本节各项分类表只含部分项目。')
        def estimated_chapter(base,note,book):
            next(p for p in note.paragraphs if '金额单位' in p.text).insert_paragraph_before('本章各项分类表均按评估公允价值列示。')
        def fair_value(base,note,book):
            note.add_paragraph('上表金额均按评估公允价值列示。')
        def different_owner(base,note,book):
            note.add_paragraph('上表为母公司口径。')
        def exchanged_columns(base,note,book):
            note.tables[0].cell(0,1).text='期末余额'
            note.tables[0].cell(0,4).text='年初余额'
        def contrary_day(base,note,book):
            note.add_paragraph('上表期末余额为2037年8月31日。')
        def same_totals(base,note,book):
            for r,col in ((1,'105.00'),(2,'55.00'),(10,'80.00'),(11,'30.00')):
                note.tables[0].cell(r,4).text=col
            book['B4']=80
        for mutation in (incorrect_opening,coarse,incorrect_other_cost,changed_basis,partial_chapter,estimated_chapter,fair_value,different_owner,
                         exchanged_columns,contrary_day,same_totals):
            with self.subTest(mutation=mutation.__name__):
                doc,_=self.job(category=True,mutate=mutation)
                self.assertFalse(any('2037年9月末' in p.text and '52.63%' in p.text for p in doc.paragraphs))
                self.assertFalse(any('2037年9月30日，发行人合并口径无形资产中土地使用权' in p.text for p in doc.paragraphs))
