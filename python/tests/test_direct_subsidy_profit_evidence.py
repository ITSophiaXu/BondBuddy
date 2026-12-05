import hashlib
import json
import unittest
from types import SimpleNamespace

from docx import Document

from bondbuddy_file_authoring.direct_obligations import Facts, prepare, reviewed_value, verify
from bondbuddy_file_authoring.direct_obligations_subsidy import period_fields
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from bondbuddy_file_authoring.direct_source_facts import facts_in_grid
import test_direct_narrative_closure as fixtures


class SubsidyProfitEvidence(unittest.TestCase):
    issuer = fixtures.NarrativeClosure.issuer
    setUp = fixtures.NarrativeClosure.setUp
    material = fixtures.NarrativeClosure.material
    job = fixtures.NarrativeClosure.job

    def prepare_case(self, title='发行人合并利润表', year_column='2028年度',
                     prior_profit='121.25', reported_profit=None, local_grant=None,
                     workbook_prior='2028年度', current_profit=23, other_header='2029年1-6月',
                     row_owner=None, workbook_basis=(), original_basis=()):
        self.job(['发行人为地方国有企业，主营业务包括市政基础设施建设。',
                  '发行人对地方政府补贴依赖的持续性存在风险。'],
                 [('合并利润表', [['项目', workbook_prior, '2029年1-9月'],
                              *workbook_basis,
                              ['地方政府补贴', local_grant, None], ['净利润', reported_profit, current_profit]])],
                 (['2028-12-31', '2029-06-30'], ['2028-12-31', '2029-09-30']),
                 '地方国有企业应披露地方政府补贴金额及占同期净利润的比例，并说明风险。')
        base = self.root/'baseline.docx'
        doc = Document(base)
        doc.add_paragraph(title)
        doc.add_paragraph('单位：万元')
        table = doc.add_table(rows=2+len(original_basis), cols=3 if row_owner is None else 4)
        for row, fields in zip(table.rows, [('项目', year_column, other_header),
                                            *original_basis,
                                            ('净利润', prior_profit, '51.32')]):
            for cell, value in zip(row.cells, fields):
                cell.text = value
        if row_owner is not None:
            table.cell(0,3).text='报表主体'
            table.cell(1,3).text=row_owner
        doc.save(base)
        self.data['baseline_sha256'] = self.data['materials'][0]['sha256'] = hashlib.sha256(base.read_bytes()).hexdigest()
        (self.root/'input.json').write_text(json.dumps(self.data), encoding='utf-8')
        paths = prepare(self.root)
        ops = json.loads((self.root/paths['plan']).read_bytes())['operations']
        groups = json.loads((self.root/paths['groups']).read_bytes())['groups']
        ledger = json.loads((self.root/paths['ledger']).read_bytes())['obligations']
        gap, = [item for item in ledger if item['kind']=='knowledge_disclosure_gap']
        paper = self.root/'clean.docx'
        apply_protected_edits(base, self.root/'tracked.docx', paper, 'QA', ops)
        self.assertIn(gap['expected'], [p.text for p in Document(paper).paragraphs])
        return gap, groups

    def test_discloses_supported_profit_separately_for_each_period(self):
        gap, _ = self.prepare_case()
        self.assertEqual([(g['period'], g['label']) for g in gap['documentary_gaps']],
                         [('2028-12-31','地方政府补贴金额'), ('2029-09-30','地方政府补贴金额')])
        self.assertIn('121.25万元', gap['expected'])
        self.assertIn('23万元', gap['expected'])
        self.assertNotIn('51.32', gap['expected'])
        self.assertTrue(any('#docx/t/' in ref for ref in gap['evidence']))
        self.assertTrue(verify(self.root,self.root/'clean.docx')['ok'])

    def test_rejects_forecast_parent_and_out_of_period_profits(self):
        for title, column in [('母公司利润表','2028年度'),('管理层预测合并利润表','2028年度'),
                              ('发行人合并利润表','2028年度（预测）'),('发行人合并利润表','2027年度')]:
            with self.subTest(title=title, column=column):
                gap, _ = self.prepare_case(title=title, year_column=column)
                self.assertIn(('2028-12-31','净利润'), {(g['period'],g['label']) for g in gap['documentary_gaps']})
                self.assertNotIn('121.25',gap['expected'])

    def test_conflicting_comparative_profits_keep_both_references(self):
        gap, _ = self.prepare_case(reported_profit=333)
        item, = [g for g in gap['documentary_gaps'] if g['period']=='2028-12-31' and g['label']=='净利润']
        self.assertEqual(item['reason'],'conflicting_current_sources')
        self.assertTrue(any('#xlsx/' in ref for ref in item['evidence']))
        self.assertTrue(any('#docx/t/' in ref for ref in item['evidence']))

    def test_forecast_column_is_excluded_from_both_independent_operands(self):
        gap, groups=self.prepare_case(workbook_prior='2028年度（管理层预测）',
                                      year_column='2027年度',reported_profit=121,local_grant=48.4)
        self.assertFalse(any(g['kind']=='knowledge_disclosure' for g in groups))
        self.assertEqual({g['label'] for g in gap['documentary_gaps'] if g['period']=='2028-12-31'},
                         {'地方政府补贴金额','净利润'})
        self.assertIn('23万元',gap['expected'])

    def test_matching_rounding_prefers_the_more_precise_reported_profit(self):
        gap, _=self.prepare_case(reported_profit=121)
        self.assertEqual([g['label'] for g in gap['documentary_gaps'] if g['period']=='2028-12-31'],
                         ['地方政府补贴金额'])
        self.assertIn('121.25万元',gap['expected'])

    def test_subordinate_basis_rows_exclude_only_the_affected_period(self):
        for label, rejected in [('口径','管理层预测'),('报表口径','母公司'),('币种','美元'),
                                ('项目','管理层预测'),('','美元')]:
            with self.subTest(label=label):
                admitted='人民币' if rejected=='美元' else '合并'
                basis=[(label, rejected, admitted)]
                gap, groups=self.prepare_case(workbook_basis=basis,original_basis=basis,
                                              reported_profit=121,local_grant=48.4)
                self.assertFalse(any(g['kind']=='knowledge_disclosure' for g in groups))
                self.assertEqual({g['label'] for g in gap['documentary_gaps'] if g['period']=='2028-12-31'},
                                 {'地方政府补贴金额','净利润'})
                self.assertIn('23万元',gap['expected'])

    def test_qualifier_applies_after_secondary_amount_heading_and_before_data(self):
        gap,groups=self.prepare_case(workbook_basis=[('','金额','金额'),('报表口径','母公司','合并')],
                                     year_column='2027年度',reported_profit=121,local_grant=48.4)
        self.assertFalse(any(g['kind']=='knowledge_disclosure' for g in groups))
        self.assertIn('23万元',gap['expected'])

    def test_description_and_data_source_subheadings_bind_the_actual_column_only(self):
        examples=[('数据来源','管理层预测','经审计财务报表'),('说明','管理层预测','实际'),
                  ('数据类型','母公司','合并'),('备注','USD','人民币')]
        for label,excluded,actual in [*examples,('远江商贸有限公司','母公司','合并')]:
            with self.subTest(label=label):
                meta=dict(issuer=self.issuer,scope='consolidated',unit='万元',topic='income',stamp='2029-12-31')
                rows=[['项目','2028年度','2029年度'],[label,excluded,actual],['净利润','121','150'],
                      ['地方政府补贴','48.4','30']]
                found=facts_in_grid(rows,meta,lambda r,c:f'book#cell/{r}/{c}',[])
                index=Facts(found,self.issuer)
                index.statement_series=SimpleNamespace(pairs={})
                first=period_fields(index,'consolidated','2028-12-31',['source'])[0]
                second=period_fields(index,'consolidated','2029-12-31',['source'])[0]
                if label=='远江商贸有限公司':
                    self.assertEqual(first['share_percent'],'40')
                    self.assertEqual(second['basis_sources'],[])
                else:
                    self.assertIsNone(first)
                    self.assertIn('book#cell/1/2',second['basis_sources'])
                self.assertEqual(second['share_percent'],'20')

    def test_only_the_applicable_historical_column_and_row_owner_can_prove_profit(self):
        gap,_=self.prepare_case(other_header='2029年1-6月（母公司预测）',row_owner=self.issuer)
        self.assertIn('121.25万元',gap['expected'])
        gap,_=self.prepare_case(row_owner='远江担保有限公司')
        self.assertNotIn('121.25万元',gap['expected'])

    def test_rounded_historical_zero_does_not_prove_exact_zero(self):
        gap,groups=self.prepare_case(prior_profit='0.00',local_grant=48.5)
        self.assertFalse(any(g['kind']=='knowledge_disclosure' for g in groups))
        self.assertNotIn('分母为零',gap['expected'])
        self.assertIn('0.00万元',gap['expected'])

    def test_display_drops_subcent_float_dust(self):
        gap,_=self.prepare_case(current_profit=0.100000000000057)
        self.assertNotIn('00000000000057',gap['expected'])
        self.assertRegex(gap['expected'],r'同期净利润为0\.10*万元')

    def test_historical_denominator_binds_to_rule_when_subsidy_is_known(self):
        gap, groups = self.prepare_case(local_grant=48.5)
        self.assertEqual({g['period'] for g in gap['documentary_gaps']},{'2029-09-30'})
        group, = [g for g in groups if g['kind']=='knowledge_disclosure']
        entry, = group['calculations']
        self.assertEqual(entry['share_percent'],'40')
        self.assertTrue(any('#docx/t/' in ref for ref in entry['denominator_sources']))
        self.assertTrue(set(entry['denominator_sources'])<=set(group['evidence']))
        text='2028年度，地方政府补贴金额为48.5万元，占同期净利润的40%，补贴持续性存在风险。'
        refs=[group['knowledge'][0]['source'],*entry['numerator_sources']]
        header=next(s for s in group['evidence'] if '#docx/t/' in s and '/0/' in s)
        op=dict(kind='insert_after',new=text,evidence=[*refs,header])
        self.assertFalse(reviewed_value(group,op,text))
        op['evidence']=[*refs,*entry['denominator_sources']]
        self.assertTrue(reviewed_value(group,op,text))
        rounded=text.replace('48.5万元','48.50万元').replace('40%','40.0%')
        self.assertTrue(reviewed_value(group,{**op,'new':rounded},rounded))
        for owner in ('担保人母公司','其他发行人','预测合并口径','子公司'):
            wrong=text.replace('地方政府补贴金额',owner+'地方政府补贴金额')
            self.assertFalse(reviewed_value(group,{**op,'new':wrong},wrong))
        for wrong in ('以下金额均为担保人母公司口径。'+text,text.replace('2028年度','2028年12月31日'),
                      text+'2028年度，地方政府补贴金额为999.99万元。',
                      text+'同期净利润为999,999万元。',text+'另达成各方不可撤销担保并承担全部债务。',
                      '本段所涉为担保人。'+text,text.replace('48.5万元','0亿元'),text.replace('存在风险','不存在风险'),
                      text.replace('持续性存在风险','持续性得到财政部门的承诺')):
            with self.subTest(wrong=wrong):
                self.assertFalse(reviewed_value(group,{**op,'new':wrong},wrong))

    def test_submitted_paragraph_is_checked_against_the_current_source_cells_after_writing(self):
        _,groups=self.prepare_case(local_grant=48.5)
        group,=[g for g in groups if g['kind']=='knowledge_disclosure']
        fields=('old','location','evidence')
        op=dict(kind='insert_after',obligation_id=group['id'],new=group['suggested_insert'],
                **{key:group[key] for key in fields})
        plan=json.loads((self.root/self.paths['plan']).read_bytes())['operations']
        base,tracked,clean=(self.root/name for name in ('baseline.docx','marked.docx','clean.docx'))

        def signed_report():
            ops=[*plan,op]
            apply_protected_edits(base,tracked,clean,'QA',ops)
            self.assertEqual(verify_protected_edits(base,tracked,clean,'QA',ops)['status'],'passed')
            self.assertIn(op['new'],[p.text for p in Document(clean).paragraphs])
            (self.root/'decision.json').write_text(json.dumps({'operations':[op]}),encoding='utf-8')
            return verify(self.root,clean,'decision.json')

        result=signed_report()
        self.assertTrue(result['ok'],result['issues'])
        # A self-consistent modification of both the offered amount and the resulting Word text is still wrong.
        group['calculations'][0].update(amount_yuan='727500',share_percent='60')
        op['new']=op['new'].replace('48.50万元','72.75万元').replace('40.00%','60.00%')
        group['suggested_insert']=op['new']
        (self.root/self.paths['groups']).write_text(json.dumps({'groups':groups}),encoding='utf-8')
        result=signed_report()
        self.assertFalse(result['ok'])
        self.assertIn(group['id'],[issue.get('id') for issue in result['issues']])
