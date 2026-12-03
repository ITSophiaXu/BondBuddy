"""Synthetic, independently located paragraph disclosures and documentary gaps."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify


class NarrativeClosure(unittest.TestCase):
    issuer = '合成紫云实业有限公司'
    old = '截至2030年6月末，合并短期借款为7.00万元，长期借款为20.00万元，债权人有权提前要求偿付。'

    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)

    def material(self, name, role):
        return dict(path=name, role=role, sha256=hashlib.sha256((self.root/name).read_bytes()).hexdigest())

    def job(self, paragraphs, sheets, periods=None, rule=None):
        doc = Document()
        doc.add_paragraph(self.issuer)
        for line in paragraphs:
            doc.add_paragraph(line)
        doc.save(self.root/'baseline.docx')
        wb = Workbook()
        wb.remove(wb.active)
        for name, rows in sheets:
            sheet = wb.create_sheet(name)
            for row in [[self.issuer], ['单位：万元'], *rows]:
                sheet.append(row)
        wb.save(self.root/'statement.xlsx')
        wb.close()
        def period(end):
            return dict(end=end, scope='consolidated')
        originals, targets = periods or (['2030-06-30'], ['2030-09-30'])
        base = self.material('baseline.docx', 'historical')
        base['source_information'] = dict(relation='same_issuer', issuer_name=self.issuer)
        self.data = dict(input_hash='c'*64, baseline_path=base['path'], baseline_sha256=base['sha256'],
                         source_reporting_periods=list(map(period, originals)), materials=[base, self.material('statement.xlsx','financial')],
                         target=dict(issuer_name=self.issuer, details=dict(target_reporting_periods=list(map(period, targets)))))
        if rule:
            (self.root/'rule.md').write_text(rule, encoding='utf-8')
            self.data['knowledge'] = [dict(local_path='rule.md',sha256=hashlib.sha256(rule.encode()).hexdigest())]
        (self.root/'input.json').write_text(json.dumps(self.data), encoding='utf-8')
        paths = prepare(self.root)
        self.paths = paths
        read = lambda k: json.loads((self.root/paths[k]).read_text(encoding='utf-8'))
        self.items, self.ops, self.groups = read('ledger')['obligations'], read('plan')['operations'], read('groups')['groups']

    def write_and_verify(self, ops=None, change_anchor=None):
        doc = Document(self.root/'baseline.docx')
        originals = list(doc.paragraphs)
        for op in reversed(ops if ops is not None else self.ops):
            anchor = originals[int(op['location'].split('/')[-1])]
            self.assertEqual(op['kind'], 'insert_after')
            anchor._p.addnext(doc.add_paragraph(op['new'])._p)
        if change_anchor:
            next(p for p in originals if p.text == change_anchor).text = '历史文字已删除'
        doc.save(self.root/'result.docx')
        return verify(self.root, self.root/'result.docx')

    @staticmethod
    def statement(rows):
        return ('合并资产负债表', [['项目','2030年6月末','2030年9月末'], *rows])

    def test_scoped_mixed_amounts_conflicts_and_source_positions(self):
        rows = [['短期借款',7,8.5],['长期借款',20,21]]
        self.job([self.old], [self.statement(rows), ('合并资产负债表(副本)', [['项目','2030年9月末'],['长期借款',28]])])
        self.assertEqual(len(self.ops),1)
        op = self.ops[0]
        self.assertIn('短期借款为8.5',op['new'])
        self.assertNotRegex(op['new'],r'长期借款为(?:21|28)')
        result = self.write_and_verify()
        self.assertTrue(result['ok'],result)
        self.assertEqual(result['documentary_gap_count'],1)
        self.assertEqual(result['required_unresolved_count'],0)
        gap = result['pending'][0]
        self.assertEqual((gap['label'],gap['period'],gap['scope']),('长期借款','2030-09-30','consolidated'))
        self.assertGreaterEqual(sum('xlsx/' in r for r in gap['evidence']),2)
        self.assertFalse(self.write_and_verify(change_anchor=self.old)['ok'])
        # A self-consistent forged plan and clean paragraph are independently rejected.
        op['new'] = op['new'].replace('8.5','9.5')
        (self.root/self.paths['plan']).write_text(json.dumps({'operations':self.ops}),encoding='utf-8')
        self.assertFalse(self.write_and_verify()['ok'])

    def test_each_metric_stays_with_its_own_scope_period_and_business_topic(self):
        text = '截至2029年6月末，合并短期借款为7万元；截至2030年6月末，合并长期借款为20万元。'
        self.job([text], [('合并资产负债表', [['项目','2029年6月末','2029年9月末','2030年6月末','2030年9月末'],
                                         ['短期借款',7,8,90,99],['长期借款',12,13,20,21]]),
                          ('母公司资产负债表',[['项目','2030年9月末'],['长期借款',888]])],
                 (['2029-06-30','2030-06-30'],['2029-09-30','2030-09-30']))
        self.assertEqual(len(self.ops),1)
        self.assertEqual({(b['label'],b['period'],b['value']) for b in self.items[0]['fact_bindings']},
                         {('短期借款','2029-09-30','8'),('长期借款','2030-09-30','21')})
        self.assertTrue(self.write_and_verify()['ok'])

    def test_unknown_scope_and_third_party_or_conditional_anchor_remain_unverified(self):
        ps = ['截至2030年6月末，短期借款为7万元。','截至2030年6月末，担保人合并短期借款为7万元。',
              '截至2030年6月末，如合并短期借款超过7万元，则需提前清偿。']
        self.job(ps,[self.statement([['短期借款',7,8]]),
                     ('母公司资产负债表',[['项目','2030年6月末','2030年9月末'],['短期借款',7,88]])])
        self.assertEqual(self.ops,[])
        result=self.write_and_verify()
        self.assertFalse(result['ok'])
        self.assertGreater(result['required_unresolved_count'],0)
        self.assertEqual(result['documentary_gap_count'],0)

    def test_only_missing_target_amount_is_registered_against_dated_source(self):
        self.job(['截至2030年6月末，合并长期借款为20万元。'],
                 [self.statement([['长期借款',20,None],['短期借款',7,8]])])
        self.assertEqual(len(self.ops),1)
        result = self.write_and_verify()
        self.assertTrue(result['ok'],result)
        self.assertEqual(result['documentary_gap_count'],1)
        self.assertEqual(result['pending'][0]['label'],'长期借款')
        self.assertIn('2030年9月30日',self.ops[0]['new'])
        self.assertNotIn('为20',self.ops[0]['new'])

    def test_named_other_issuer_cannot_be_authorized_by_equal_historical_amount(self):
        source = self.statement([['短期借款',7,11]])
        self.job(['截至2030年6月末，合成乙有限公司合并短期借款为7万元。'],[source])
        self.assertEqual(self.ops,[])
        self.assertTrue(any(x.get('reason')=='historical_scope_exclusion' for x in self.items))
        old='截至2030年6月末，合并短期借款为7万元。若子公司未能按时偿还，债权人有权提前要求偿付。'
        self.job([old],[source])
        self.assertEqual(len(self.ops),1)
        self.assertIn('短期借款为11万元',self.ops[0]['new'])
        self.assertTrue(self.write_and_verify()['ok'])

    def test_subsidy_gap_identifies_each_period_and_input_and_excludes_other_income(self):
        self.job(['发行人为地方国有企业，主营业务包括市政基础设施建设。','地方政府补贴持续性存在风险。'],
                 [('合并利润表',[['项目','2029年1-9月','2030年1-9月'],['其他收益',999,888],['净利润',30,None]])],
                 (['2029-06-30','2030-06-30'],['2029-09-30','2030-09-30']),
                 '地方国有企业应披露地方政府补贴金额及占同期净利润的比例和占比，并说明风险。')
        self.assertEqual(len(self.ops),1)
        self.assertNotRegex(self.ops[0]['new'],r'999|888')
        result = self.write_and_verify()
        self.assertTrue(result['ok'],result)
        self.assertEqual({(x['period'],x['label']) for x in result['pending']},
                         {('2029-09-30','地方政府补贴金额'),('2030-09-30','地方政府补贴金额'),('2030-09-30','净利润')})
        self.assertTrue(all(any('#xlsx/' in ref for ref in x['evidence']) for x in result['pending']))
        self.assertEqual(result['documentary_gap_count'],3)

    def test_coordinated_amounts_and_conditional_or_other_subject_after_comma(self):
        source = self.statement([['短期借款',7,11],['长期借款',20,21]])
        self.job(['截至2030年6月末，合并短期借款和长期借款分别为7万元和20万元，子公司另有其他融资。',
                  '截至2030年6月末，若触发提前还款，合并短期借款为7万元。'],[source])
        self.assertEqual(len(self.ops),1)
        self.assertIn('短期借款为11万元',self.ops[0]['new'])
        self.assertIn('长期借款为21万元',self.ops[0]['new'])
        self.assertTrue(self.write_and_verify()['ok'])

    def test_existing_subsidy_survives_unknown_or_zero_net_profit(self):
        self.job(['发行人为地方国有企业，主营业务包括市政基础设施建设。','地方政府补贴持续性存在风险。'],
                 [('合并利润表',[['项目','2029年1-9月','2030年1-9月'],['地方政府补贴',3,4],['净利润',0,None]])],
                 (['2029-06-30','2030-06-30'],['2029-09-30','2030-09-30']),
                 '地方国有企业应披露地方政府补贴金额及占同期净利润的比例和占比，并说明风险。')
        self.assertIn('地方政府补贴金额为30000元',self.ops[0]['new'])
        self.assertIn('地方政府补贴金额为40000元',self.ops[0]['new'])
        self.assertIn('分母为零无法计算',self.ops[0]['new'])
        report=self.write_and_verify()
        self.assertTrue(report['ok'],report)
        self.assertEqual([(x['label'],x['reason']) for x in report['pending']],
                         [('净利润','net_profit_is_zero'),('净利润','current_field_unverified')])

    def test_scope_named_later_does_not_change_earlier_clause(self):
        text='截至2030年6月末，短期借款为7万元；母公司长期借款为20万元。'
        self.job([text],[self.statement([['短期借款',7,11]]),
                 ('母公司资产负债表',[['项目','2030年6月末','2030年9月末'],['短期借款',70,88],['长期借款',20,21]])])
        for entries in [self.data['source_reporting_periods'],self.data['target']['details']['target_reporting_periods']]:
            entries[0]['scope']=None
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        paths=prepare(self.root)
        ops=json.loads((self.root/paths['plan']).read_text(encoding='utf-8'))['operations']
        self.assertEqual(len(ops),1)
        self.assertIn('合并口径短期借款为11万元',ops[0]['new'])
        self.assertIn('母公司口径长期借款为21万元',ops[0]['new'])
        self.assertNotIn('为88万元',ops[0]['new'])

    def test_growth_field_remains_separate_when_current_balance_or_opening_base_is_missing(self):
        text='截至2030年6月末，合并短期借款为7万元，长期借款较年初增幅为12%。'
        for target in [None,22]:
            self.job([text],[self.statement([['短期借款',7,None],['长期借款',20,target],['流动资产合计',100,110]])])
            report=self.write_and_verify()
            self.assertTrue(report['ok'],report)
            gap=next(x for x in report['pending'] if x.get('measure')=='growth_from_year_open')
            self.assertEqual((gap['label'],gap['base_period']),('长期借款','2029-12-31'))
            self.assertIn('长期借款较年初增幅待核实',self.ops[0]['new'])
            self.assertNotIn('12%',self.ops[0]['new'])

    def test_share_in_adjacent_clause_reconciles_both_named_fields(self):
        source=self.statement([['短期借款',7,11],['流动资产合计',70,50]])
        self.job(['截至2030年6月末，合并短期借款为7万元，占流动资产比例为10.0%。'],[source])
        self.assertIn('短期借款占流动资产比例为22.0%',self.ops[0]['new'])
        self.assertTrue(self.write_and_verify()['ok'])

    def test_intervening_unknown_amount_clears_the_previous_share_numerator(self):
        source=self.statement([['短期借款',7,11],['流动资产合计',70,50]])
        self.job(['截至2030年6月末，合并短期借款为7万元，已质押债券为2万元，占流动资产比例为4%。'],[source])
        self.assertIn('短期借款为11万元',self.ops[0]['new'])
        self.assertNotIn('22%',self.ops[0]['new'])
        self.assertFalse(any(x.get('measure')=='share' for i in self.items for x in i.get('fact_bindings',())))
        self.assertTrue(any(g.get('unbound_fields',{}).get('流动资产')=='ratio_or_change_not_bound' for g in self.groups))
        self.assertFalse(self.write_and_verify()['ok'])

    def test_scoped_review_can_use_verified_replace_or_a_separate_statement(self):
        old='截至2030年6月末，发行人合并短期借款账列金额为7万元，债权人有权提前要求偿付。'
        self.job([old],[self.statement([['短期借款',7,11]])])
        group=next(g for g in self.groups if g['kind']=='narrative')
        self.assertIn('replace',group['allowed_actions'])
        self.assertIn('insert_after',group['allowed_actions'])
        for action in ['replace','insert_after']:
            doc=Document(self.root/'baseline.docx')
            op=dict(kind=action,new=group['suggested_'+('replace' if action=='replace' else 'insert')],
                    old=old,obligation_id=group['id'],location=group['location'],evidence=group['evidence'])
            if action=='replace':
                self.assertIn('债权人有权提前要求偿付',op['new'])
                doc.paragraphs[-1].text=op['new']
            else:
                doc.add_paragraph(op['new'])
            doc.save(self.root/'review.docx')
            (self.root/'decision.json').write_text(json.dumps({'operations':[op]}),encoding='utf-8')
            self.assertTrue(verify(self.root,self.root/'review.docx','decision.json')['ok'])

    def series_job(self,percent='10%、20%和30%',extra='',parent=False,repeated=False):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        columns=['项目','2028年末','2029年末','2030年6月末','2030年9月末']
        nums=[12,12,12,24] if repeated else [10,24,45,24]
        dens=[120,120,120,96] if repeated else [100,120,150,96]
        values=['、'.join(str(v)+'万元' for v in nums[:2])+'和'+str(nums[2])+'万元']
        old=f'最近两年及一期末，发行人短期借款分别为{values[0]}，占当期末流动资产的比例分别为{percent}。'+extra
        tables=[('合并资产负债表',[columns,['短期借款',*nums],['流动资产合计',*dens]])]
        if parent:
            tables.append(('母公司资产负债表',[columns,['短期借款',*nums],['流动资产合计',*dens]]))
        self.job([old],tables,periods)
        if parent:
            for entries in [self.data['source_reporting_periods'],self.data['target']['details']['target_reporting_periods']]:
                for entry in entries:
                    entry['scope']=None
            (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
            self.paths=prepare(self.root)
            self.items=json.loads((self.root/self.paths['ledger']).read_text(encoding='utf-8'))['obligations']
            self.ops=json.loads((self.root/self.paths['plan']).read_text(encoding='utf-8'))['operations']
            self.groups=json.loads((self.root/self.paths['groups']).read_text(encoding='utf-8'))['groups']
        return old

    def test_entire_historical_financial_series_binds_each_operand_and_its_order(self):
        self.series_job()
        share=next(b for i in self.items for b in i.get('fact_bindings',[]) if b.get('measure')=='share')
        self.assertEqual(share['value'],'25')
        witness=share['series_proof']['periods']
        self.assertEqual([x['period'] for x in witness],['2028-12-31','2029-12-31','2030-06-30'])
        self.assertTrue(all(x['numerator_sources'] and x['denominator_sources'] for x in witness))
        self.assertTrue(self.write_and_verify()['ok'])

    def test_failed_or_nonunique_historical_series_cannot_authorize_current_share(self):
        for perc,duplicate,repeat in [('10%、29%和30%',False,False),('10%、20%和30%',True,False),
                                      ('10%、10%和10%',False,True),('30%、20%和10%',False,False)]:
            with self.subTest(percent=perc,duplicate=duplicate,repeated=repeat):
                self.series_job(perc,parent=duplicate,repeated=repeat)
                self.assertFalse(any(b.get('measure')=='share' for i in self.items for b in i.get('fact_bindings',[])))
                self.assertTrue(any(g.get('unbound_fields',{}).get('流动资产')=='historical_series_not_reconciled'
                                    for g in self.groups))

    def test_valid_series_cannot_discharge_a_later_unproved_movement(self):
        self.series_job(extra='2030年6月末，发行人短期借款较上年度末减少5万元。')
        self.assertTrue(any(b.get('measure')=='share' for i in self.items for b in i.get('fact_bindings',[])))
        self.assertTrue(any('短期借款' in g.get('unbound_fields',{}) for g in self.groups))
        self.assertFalse(self.write_and_verify()['ok'])

    def test_series_uses_issuer_statements_and_excludes_target_company_and_pro_forma_tables(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        old='最近两年及一期末，发行人短期借款分别为10万元、24万元和45万元，占当期末流动资产的比例分别为10%、20%和30%。'
        for issuer_table in (True,False):
            self.job([old],[('合并资产负债表',[['项目','2030年9月末'],['短期借款',24],['流动资产合计',96]])],periods)
            doc=Document(self.root/'baseline.docx')
            captions=['表1-1 茶山工贸合并资产负债表','表2-1 发行人备考合并资产负债表']
            if issuer_table:
                captions.append('表3-1 发行人最近两年及一期末合并资产负债表')
            for title in captions:
                doc.add_paragraph(title)
                doc.add_paragraph('单位：万元')
                table=doc.add_table(rows=0,cols=4)
                debts=[10,24,45] if title==captions[-1] else [9,20,40]
                for row in [['项目','2028年末','2029年末','2030年6月末'],['短期借款',*debts],['流动资产合计',100,120,150]]:
                    for cell,v in zip(table.add_row().cells,row):
                        cell.text=str(v)
            doc.save(self.root/'baseline.docx')
            sha=self.material('baseline.docx','historical')['sha256']
            self.data['baseline_sha256']=self.data['materials'][0]['sha256']=sha
            (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
            paths=prepare(self.root)
            items=json.loads((self.root/paths['ledger']).read_text(encoding='utf-8'))['obligations']
            proved=[b for i in items for b in i.get('fact_bindings',[]) if b.get('measure')=='share']
            self.assertEqual(len(proved),int(issuer_table))

    def test_income_series_with_pro_forma_workbook_only_cannot_supply_a_current_issuer_ratio(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        old='报告期内，发行人销售费用分别为10万元、24万元和45万元，分别占同期营业总成本的比例分别为10%、20%及30%。'
        columns=['项目','2028年度','2029年度','2030年1-6月','2030年1-9月']
        for official in [True,False]:
            book=[('发行人备考合并利润表',[columns,['销售费用',10,24,45,99],['营业总成本',100,120,150,99]])]
            if official:
                book.append(('合并利润表',[columns,['销售费用',10,24,45,24],['营业总成本',100,120,150,96]]))
            self.job([old],book,periods)
            shares=[b for i in self.items for b in i.get('fact_bindings',[]) if b.get('measure')=='share']
            if official:
                self.assertEqual([b['value'] for b in shares],['25'])
                self.assertTrue(self.write_and_verify()['ok'])
            else:
                self.assertFalse(shares)
                self.assertTrue(any(g.get('unbound_fields') for g in self.groups))

    def test_generic_titles_do_not_override_pro_forma_or_other_subject_headers(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        old='报告期内，发行人销售费用分别为10万元、24万元和45万元，分别占同期营业总成本的比例分别为10%、20%及30%。'
        columns=['项目','2028年度','2029年度','2030年1-6月','2030年1-9月']
        for header in ['发行人备考合并利润表','交易标的合并利润表','合成其他主体有限公司财务报表']:
            with self.subTest(header=header):
                self.job([old],[('合并利润表',[[header],columns,['销售费用',10,24,45,24],['营业总成本',100,120,150,96]])],periods)
                self.assertFalse(any(b.get('measure')=='share' for i in self.items for b in i.get('fact_bindings',())))
                self.job([old],[('合并利润表',[['项目','2030年1-9月'],['销售费用',24],['营业总成本',96]])],periods)
                doc=Document(self.root/'baseline.docx')
                for line in (header,'合并利润表','单位：万元'):
                    doc.add_paragraph(line)
                t=doc.add_table(rows=0,cols=4)
                for row in [columns[:4],['销售费用',10,24,45],['营业总成本',100,120,150]]:
                    for cell,v in zip(t.add_row().cells,row):
                        cell.text=str(v)
                doc.save(self.root/'baseline.docx')
                sha=self.material('baseline.docx','historical')['sha256']
                self.data['baseline_sha256']=self.data['materials'][0]['sha256']=sha
                (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
                paths=prepare(self.root)
                items=json.loads((self.root/paths['ledger']).read_text(encoding='utf-8'))['obligations']
                self.assertFalse(any(b.get('measure')=='share' for i in items for b in i.get('fact_bindings',())))
