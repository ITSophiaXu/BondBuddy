import copy
import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import q,paragraph_text,serialized
from bondbuddy_file_authoring.check import stories
from test_financial_eval_regressions import table,plan,doc,AUTHOR,assert_reject


class FinancialNoCorruptionTests(unittest.TestCase):
    def test_gross_nature_table_cannot_take_statement_net_total(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        t=table(old,'表：采用组合方法计提坏账准备的其他应收款 单位：万元',
                [['项目','2024年末'],['往来组合','60'],['保证金组合','40'],['合计','100']])
        source=doc();table(source,'合并资产负债表 单位：万元',
                [['项目','2025年6月末'],['其他应收款','110'],['资产总计','200']])
        locked=plan(old,source,('2024-12-31',),('2025-06-30',))
        baseline=copy.deepcopy(old._element)
        # A model has correctly used the gross nature amounts, not the net line.
        from bondbuddy_file_authoring.word_patch import Patcher
        patcher=Patcher(old._element,True,AUTHOR)
        for c,v in [(t.cell(0,1),'2025年6月末'),(t.cell(1,1),'70'),(t.cell(2,1),'50'),(t.cell(3,1),'120')]:
            pp=c.paragraphs[0]._element;patcher.patch(pp,paragraph_text(pp),v)
        f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(f.table_layout(old._element.find(q('body')).find(q('tbl')))[-1][1]['text'],'120')
        assert_reject(self,baseline,old._element)

    def test_related_party_rows_are_not_whole_issuer_balances(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        t=table(old,'发行人关联交易明细 单位：万元',
                [['项目','交易对手','2024年末'],['其他应收款','甲企业','10'],['其他应收款','乙企业','20']])
        source=doc();table(source,'合并资产负债表 单位：万元',
                [['项目','2024年末'],['其他应收款','100'],['资产总计','200']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        before=copy.deepcopy(old._element)
        result=f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual([r[2]['text']for r in f.table_layout(old._element.body.find(q('tbl')))[1:]],['10','20'])
        self.assertTrue(result.get('safety_findings'))
        assert_reject(self,before,old._element)

    def test_finance_lease_prose_cannot_take_payable_including_special_funds(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        old.add_paragraph('发行人长期应付款主要为融资租赁款。2024年末发行人长期应付款为30万元。')
        source=doc();source.add_paragraph('2024年末')
        table(source,'合并资产负债表 单位：万元',[['项目','2024年末'],['长期应付款','80'],['资产总计','100']])
        table(source,'长期应付款 单位：万元',[['项目','2024年末'],['长期应付款','30'],['专项应付款','50'],['合计','80']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        before=copy.deepcopy(old._element)
        f.repair_document(old._element,locked,AUTHOR)
        self.assertIn('30万元',paragraph_text(old._element.body[-2]))
        assert_reject(self,before,old._element)

    def test_poisoned_expected_cannot_break_composition_sum(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'发行人资产结构 单位：万元',[['项目','2024年末'],['货币资金','40'],['存货','60'],['资产总计','100']])
        source=doc();table(source,'合并资产负债表 单位：万元',
                [['项目','2024年末'],['货币资金','40'],['存货','60'],['资产总计','100']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        for p in locked['positions']:
            if p.get('account')=='资产总计':p['expected']='9990000'
        frozen=copy.deepcopy(locked);before=copy.deepcopy(old._element)
        report=f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(locked,frozen)
        self.assertEqual(f.table_layout(old._element.body.find(q('tbl')))[-1][1]['text'],'100')
        self.assertTrue(any(x['reason']=='financial_reconciliation_rejected'for x in report.get('safety_findings',[])))
        self.assertEqual(report['total'],len(locked['positions']))
        self.assertNotEqual(f.summary(report)['status'],'passed')
        assert_reject(self,before,old._element)

    def test_balance_reconciliation_rolls_back_only_bad_table(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'发行人合并资产负债表 单位：万元',
                [['项目','2024年末'],['资产总计','100'],['负债合计','40'],['所有者权益合计','60']])
        old.add_paragraph('2024年度发行人净利润为5万元。')
        source=doc();table(source,'合并资产负债表 单位：万元',
                [['项目','2024年末'],['资产总计','100'],['负债合计','40'],['所有者权益合计','60']])
        table(source,'合并利润表 单位：万元',[['项目','2024年度'],['净利润','9']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        for p in locked['positions']:
            if p.get('account')=='资产总计':p['expected']='9000000'
        before=copy.deepcopy(old._element)
        report=f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(f.table_layout(old._element.body.find(q('tbl')))[1][1]['text'],'100')
        self.assertIn('9万元',paragraph_text(old._element.body[-2]))
        self.assertTrue(report.get('safety_findings'))
        assert_reject(self,before,old._element)

    def test_existing_correct_current_series_gets_no_old_period_annotation(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        old.add_paragraph('最近两年及一期末，发行人应收账款分别为10万元、20万元和30万元，占流动资产比例分别为10%、20%和30%。')
        source=doc();table(source,'合并资产负债表 单位：万元',
                [['项目','2025年9月末','2024年末','2023年末'],['应收账款','40','20','10'],['资产总计','200','100','50']])
        locked=plan(old,source,('2023-12-31','2024-12-31','2025-06-30'),('2023-12-31','2024-12-31','2025-09-30'))
        baseline=copy.deepcopy(old._element)
        from bondbuddy_file_authoring.word_patch import Patcher
        pp=old.paragraphs[-1]._element
        Patcher(old._element,True,AUTHOR).patch(pp,paragraph_text(pp),paragraph_text(pp).replace('30万元','40万元').replace('30%','25%'))
        f.repair_document(old._element,locked,AUTHOR)
        text=paragraph_text(old._element.body[-2])
        self.assertNotIn('2025年6月末',text)
        self.assertNotIn('末末',text)
        again=copy.deepcopy(old._element);f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(paragraph_text(old._element.body[-2]),text)
        assert_reject(self,baseline,old._element)

    def test_new_column_does_not_change_source_report_year_in_caption(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'根据2024年度审计报告披露的货币资金明细 单位：万元',
                [['项目','2024年末'],['货币资金','10'],['未披露分项','7']])
        source=doc();table(source,'合并资产负债表 单位：万元',
                [['项目','2025年6月末'],['货币资金','20'],['资产总计','100']])
        locked=plan(old,source,('2024-12-31',),('2025-06-30',))
        before=copy.deepcopy(old._element);f.repair_document(old._element,locked,AUTHOR)
        caption=paragraph_text(old._element.body[2])
        self.assertIn('2024年度审计报告',caption)
        self.assertNotIn('2025',caption)
        self.assertIn('2025年6月末',[c['text']for c in f.table_layout(old._element.body.find(q('tbl')))[0]])
        assert_reject(self,before,old._element)

    def test_rounding_children_and_unknown_values_do_not_create_false_equations(self):
        from bondbuddy_file_authoring.financial_safety import table_equations
        for rows,expected in [
            ([['项目','2025年末'],['甲类','0.33'],['乙类','0.33'],['丙类','0.33'],['合计','1.00']],True),
            ([['项目','2025年末'],['甲类','40'],['其中：受限部分','10'],['乙类','60'],['合计','100']],True),
            ([['项目','2025年末'],['甲类','40'],['乙类','-'],['合计','100']],None),
            ([['项目','2025年末'],['甲类','40'],['乙类',''],['合计','100']],None),
        ]:
            with self.subTest(rows=rows):
                d=doc();table(d,'发行人类别构成 单位：万元',rows)
                checks=table_equations(next(b for b in f.layout_document(d._element.body) if b['kind']=='t'),f)
                if expected is None:self.assertFalse(checks)
                else:self.assertTrue(checks);self.assertTrue(all(c['passed']for c in checks.values()))

    def test_gross_allowance_net_equation_is_independent_of_plan(self):
        from bondbuddy_file_authoring.financial_safety import introduced_violations,table_equations
        d=doc();t=table(d,'发行人应收款明细 单位：万元',
            [['项目','2025年末','2025年末','2025年末'],
             ['项目','账面余额','坏账准备','账面价值'],
             ['组合甲','100','5','95'],['组合乙','200','10','190'],['合计','300','15','285']])
        before=next(b for b in f.layout_document(d._element.body)if b['kind']=='t')
        checks=table_equations(before,f)
        self.assertTrue(any(k[0]=='gross_less_allowance'for k in checks))
        t.cell(2,3).text='100'
        after=next(b for b in f.layout_document(d._element.body)if b['kind']=='t')
        violations,_=introduced_violations(before,after,f)
        self.assertTrue(any(x['equation']=='gross_less_allowance'for x in violations))

    def test_old_classification_is_not_reinserted_beside_replacement_partition(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        rows=[['项目','2024年末'],*[[f'类别{n}',str(n)]for n in range(1,11)],['组合旧类','3'],['合计','58']]
        t=table(old,'发行人存货明细 单位：万元',rows)
        source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2024年末'],['存货','58'],['资产总计','100']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        # Untracked synthetic model layout; the mechanism test checks content,
        # while tracked end-to-end/restore is covered by the real replay.
        row=t._tbl.findall(q('tr'))[-2];t._tbl.remove(row)
        for name,value in [('新分类甲','1'),('新分类乙','2')]:
            cells=t.add_row().cells;cells[0].text=name;cells[1].text=value
        final=t._tbl.findall(q('tr'))[-3];t._tbl.remove(final);t._tbl.append(final)
        report=f.repair_document(old._element,locked,AUTHOR)
        labels=[r[0]['text']for r in f.table_layout(old._element.body.find(q('tbl')))]
        self.assertNotIn('组合旧类',labels)
        self.assertIn('新分类甲',labels)
        self.assertTrue(any(x['reason']=='financial_classification_restore_unproven'for x in report['safety_findings']))

    def test_gross_table_all_wrong_but_balanced_does_not_pass_semantic_guard(self):
        # Arithmetic alone cannot certify that each member came from the right
        # financial population. Net and gross are deliberately both balanced.
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'发行人款项性质明细 单位：万元',[['项目','2024年末'],['其他应收款','60'],['应收账款','40'],['合计','100']])
        source=doc();table(source,'合并资产负债表 单位：万元',
            [['项目','2024年末'],['其他应收款','30'],['应收账款','20'],['资产总计','50']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        before=copy.deepcopy(old._element);report=f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual([r[1]['text']for r in f.table_layout(old._element.body.find(q('tbl')))[1:]],['60','40','100'])
        self.assertNotEqual(f.summary(report)['status'],'passed')
        assert_reject(self,before,old._element)


    def test_component_and_total_cannot_share_statement_identity(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'发行人其他应付款明细 单位：万元',
            [['项目','2026年末'],['应付股利','7'],['其他应付款','93'],['合计','100']])
        source=doc();table(source,'合并资产负债表 单位：万元',
            [['项目','2026年末'],['其他应付款','100'],['资产总计','200']])
        locked=plan(old,source,('2026-12-31',),('2026-12-31',));before=copy.deepcopy(old._element)
        report=f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(f.table_layout(old._element.body.find(q('tbl')))[2][1]['text'],'93')
        self.assertTrue(report['safety_findings']);assert_reject(self,before,old._element)

    def test_old_category_with_dash_cannot_be_restored_into_new_partition(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        t=table(old,'发行人存货明细 单位：万元',
            [['项目','2024年末'],*[[f'类别{n}',str(n)] for n in range(1,11)],['组合旧类','3'],['合计','58']])
        source=doc();table(source,'合并资产负债表 单位：万元',
            [['项目','2024年末'],['存货','58'],['资产总计','100']])
        locked=plan(old,source,('2024-12-31',),('2024-12-31',))
        t.cell(11,1).text='-'
        cs=t.add_row().cells;cs[0].text='替代新类';cs[1].text='3'
        last=t._tbl.findall(q('tr'))[-2];t._tbl.remove(last);t._tbl.append(last)
        f.repair_document(old._element,locked,AUTHOR)
        row=next(r for r in f.table_layout(old._element.body.find(q('tbl')))if r[0]['text']=='组合旧类')
        self.assertEqual(row[1]['text'],'-')

    def test_merged_header_still_reconciles_and_blanking_cannot_erase_equation(self):
        from bondbuddy_file_authoring.financial_safety import introduced_violations,table_equations
        d=doc();t=table(d,'发行人类别构成 单位：万元',
            [['项目','2026年末','2026年末'],['项目','金额','比例(%)'],['甲类','40','40'],['乙类','60','60'],['合计','100','100']])
        t.cell(0,1).merge(t.cell(0,2))
        before=next(b for b in f.layout_document(d._element.body) if b['kind']=='t')
        self.assertTrue(table_equations(before,f))
        for value in ['120','-','']:
            with self.subTest(value=value):
                t.cell(4,1).text=value
                after=next(b for b in f.layout_document(d._element.body)if b['kind']=='t')
                self.assertTrue(introduced_violations(before,after,f)[0])

    def test_reconciliation_preserves_reliable_correction_and_ignores_unchanged_old_error(self):
        from bondbuddy_file_authoring.financial_safety import introduced_violations
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'合并资产负债表 单位：亿元',
            [['项目','2026年末'],['资产总计','11'],['负债合计','4'],['所有者权益合计','6']])
        source=doc();table(source,'合并资产负债表 单位：亿元',
            [['项目','2026年末'],['资产总计','10'],['负债合计','4'],['所有者权益合计','6']])
        locked=plan(old,source,('2026-12-31',),('2026-12-31',));before=copy.deepcopy(old._element)
        report=f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(f.table_layout(old._element.body.find(q('tbl')))[1][1]['text'],'10')
        self.assertEqual(report['reconciliation']['rolled_back_tables'],0)
        assert_reject(self,before,old._element)
        b=next(x for x in f.layout_document(before.find(q('body')))if x['kind']=='t')
        self.assertFalse(introduced_violations(b,b,f)[0])
        d=doc();table(d,'合并资产负债表 单位：亿元',
            [['项目','2026年末'],['资产总计','14'],['负债合计','4'],['所有者权益合计','6']])
        a=next(x for x in f.layout_document(d._element.body)if x['kind']=='t')
        self.assertTrue(introduced_violations(b,a,f)[0])

    def test_interest_bearing_table_keeps_reliable_borrowing_correction(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'发行人有息负债分类 单位：万元',
            [['项目','2024年末'],['短期借款','10'],['长期应付款','3'],['未知债务','2']])
        source=doc();table(source,'合并资产负债表 单位：万元',
            [['项目','2025年9月末'],['短期借款','20'],['长期应付款','80'],['资产总计','200']])
        locked=plan(old,source,('2024-12-31',),('2025-09-30',));before=copy.deepcopy(old._element)
        report=f.repair_document(old._element,locked,AUTHOR)
        rows=f.table_layout(old._element.body.find(q('tbl')))
        self.assertIn('2025年9月末',[c['text']for c in rows[0]])
        self.assertEqual(rows[1][1]['text'],'20')
        self.assertEqual(rows[2][1]['text'],'')
        self.assertTrue(any(x['reason']=='financial_identity_scope_unproven'for x in report['safety_findings']))
        assert_reject(self,before,old._element)

    def test_unknown_series_is_not_redated_without_an_advancing_neighbour(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        old.add_paragraph('最近两年及一期末，发行人的应付债券余额分别为10万元、20万元和30万元，占非流动负债比例分别为1%、2%和3%。')
        source=doc();table(source,'合并资产负债表 单位：万元',
            [['项目','2025年9月末','2024年末','2023年末'],['货币资金','4','3','2'],['资产总计','200','100','50']])
        locked=plan(old,source,('2023-12-31','2024-12-31','2025-06-30'),('2023-12-31','2024-12-31','2025-09-30'))
        before=paragraph_text(old._element.body[-2])
        f.repair_document(old._element,locked,AUTHOR)
        self.assertEqual(paragraph_text(old._element.body[-2]),before)

    def test_liability_note_corroboration_is_required_to_allow_coincident_component_and_total(self):
        for component in ['93','100']:
            with self.subTest(component=component):
                old=doc();old.add_paragraph('第五节 财务信息')
                table(old,'表：发行人其他应付款明细 单位：万元',
                    [['项目','2026年末'],['应付股利',str(100-int(component))],['其他应付款',component],['合计','100']])
                source=doc();table(source,'合并资产负债表 单位：万元',
                    [['项目','2026年末'],['其他应付款','100'],['资产总计','200']])
                table(source,'其他应付款 单位：万元',
                    [['项目','2026年末'],['应付股利',str(100-int(component))],['其他应付款',component],['合计','100']])
                locked=plan(old,source,('2026-12-31',),('2026-12-31',))
                report=f.repair_document(old._element,locked,AUTHOR)
                self.assertEqual(f.table_layout(old._element.body.find(q('tbl')))[2][1]['text'],component)
                denied=any(p['account']=='其他应付款' and p.get('label')=='其他应付款' and p.get('reason')=='financial_identity_scope_unproven'for p in report['positions'])
                if component=='100':self.assertFalse(denied)
                else:self.assertNotEqual(f.summary(report)['status'],'passed')

    def test_one_period_rollback_preserves_other_period_corrections_in_same_table(self):
        old=doc();old.add_paragraph('第五节 财务信息')
        table(old,'合并资产负债表 单位：万元',
            [['项目','2025年末','2024年末'],['资产总计','100','100'],['负债合计','40','40'],['所有者权益合计','60','60']])
        source=doc();table(source,'合并资产负债表 单位：万元',
            [['项目','2025年末','2024年末'],['资产总计','200','100'],['负债合计','80','40'],['所有者权益合计','120','60']])
        locked=plan(old,source,('2024-12-31','2025-12-31'),('2024-12-31','2025-12-31'))
        for p in locked['positions']:
            if p['account']=='资产总计'and p['period']=='2024-12-31':p['expected']='9000000'
        before=copy.deepcopy(old._element);report=f.repair_document(old._element,locked,AUTHOR)
        rows=f.table_layout(old._element.body.find(q('tbl')))
        self.assertEqual([r[1]['text']for r in rows[1:]],['200','80','120'])
        self.assertEqual([r[2]['text']for r in rows[1:]],['100','40','60'])
        self.assertEqual(report['reconciliation']['whole_table_rollbacks'],0)
        self.assertEqual(report['reconciliation']['rolled_back_periods'],1)
        assert_reject(self,before,old._element)

    def test_existing_local_period_annotation_is_not_duplicated(self):
        text='发行人应收账款（2024年末、2025年9月末）分别为10万元、20万元，占流动资产比例分别为1%、2%。'
        at=text.index('10万元');end=text.index('应收账款')+len('应收账款')
        self.assertIsNone(f.series_annotation_offset(text,0,at,end))
        self.assertIsNone(f.series_annotation_offset(text,0,text.index('20万元'),end))


if __name__=='__main__':unittest.main()
