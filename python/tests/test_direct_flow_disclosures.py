import json
import unittest

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
import test_direct_narrative_closure as fixtures
from test_direct_component_share import grid


class FlowDisclosures(unittest.TestCase):
    setUp=fixtures.NarrativeClosure.setUp
    material=fixtures.NarrativeClosure.material
    job=fixtures.NarrativeClosure.job
    issuer=fixtures.NarrativeClosure.issuer
    dates=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])

    def prepare_series(self,paragraphs,formulas=True):
        income=[['项目','2028年度','2029年度','2030年1-6月','2030年1-9月'],
                ['营业收入',100,125,50,80],['营业成本',75,100,45,64],['净利润',10,25,5,8],
                ['归属于母公司所有者的净利润',8,20,4,7],['营业外收入',2,1,1,2]]
        balance=[['项目','2027年末','2028年末','2029年末','2030年6月末','2030年9月末'],
                 ['资产总计',200,200,300,200,340],['负债合计',100,100,150,100,170],['所有者权益合计',100,100,150,100,170]]
        definitions=['发行人合并盈利能力指标计算公式如下：','1.营业毛利率=（营业收入-营业成本）/营业收入',
                     '2.平均总资产收益率=净利润/总资产平均余额','3.加权平均净资产收益率=净利润/净资产平均余额']
        self.job([*(definitions if formulas else []),*paragraphs],[('合并利润表',income)],self.dates)
        source=Document(self.root/'baseline.docx')
        for title,rows in [('合并资产负债表',balance),('合并利润表',income)]:
            source.add_paragraph('发行人'+title)
            source.add_paragraph('单位：万元')
            grid(source,[[str(v) for v in row[:-1]] for row in rows])
        source.save(self.root/'baseline.docx')
        workbook=Workbook()
        workbook.remove(workbook.active)
        for title,stamp,rows,columns in [('合并利润表','2030年1-9月',income,['本期金额','上期金额']),
                                         ('合并资产负债表','2030年9月末',balance,['期末余额','年初余额'])]:
            sheet=workbook.create_sheet(title)
            sheet.append([title])
            sheet.append(['编制单位：'+self.issuer,stamp,'单位：万元'])
            sheet.append(['项目',*columns])
            for row in rows[1:]:
                sheet.append([row[0],row[-1],row[-3]])
        workbook.save(self.root/'statement.xlsx')
        workbook.close()
        for material in self.data['materials']:
            material.update(self.material(material['path'],material['role']))
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        self.paths=prepare(self.root)
        self.items=json.loads((self.root/self.paths['ledger']).read_bytes())['obligations']
        self.ops=json.loads((self.root/self.paths['plan']).read_bytes())['operations']
        self.groups=json.loads((self.root/self.paths['groups']).read_bytes())['groups']
        return ''.join(op['new'] for op in self.ops)

    def write_and_verify(self):
        before=self.root/'baseline.docx'
        clean=self.root/'clean.docx'
        apply_protected_edits(before,self.root/'tracked.docx',clean,'BondBuddy-'+self.data['input_hash'][:12],self.ops)
        return verify(self.root,clean)

    def test_income_series_and_fixed_year_direction_are_independent(self):
        text=('2028年度、2029年度和2030年1-6月，发行人分别实现营业收入100万元、125万元和50万元，'
              '2029年公司营业收入较2028年度有所增长，预计公司业务收入能提供一定保障。')
        self.prepare_series([text])
        groups=[g for g in self.items if g.get('reason')=='current_income_series']
        self.assertEqual(len(groups),1)
        self.assertIn('2030年1-9月',groups[0]['expected'])
        self.assertIn('营业收入为80万元',groups[0]['expected'])
        self.assertFalse(any(g.get('business_questions') for g in self.groups))
        self.assertTrue(self.write_and_verify()['ok'])
        output=self.prepare_series([text.replace('有所增长','有所下降')])
        self.assertIn('变动方向与两期报表不符，待人工确认',output)
        coverage=self.write_and_verify()
        self.assertTrue(coverage['ok'])
        conflicts=[item for item in coverage['source_issues'] if item['reason']=='historical_trend_conflict']
        self.assertEqual(len(conflicts),1)
        self.assertEqual((conflicts[0]['period'],conflicts[0]['base_period']),('2029-12-31','2028-12-31'))
        self.assertGreaterEqual(sum('#docx/t/' in ref for ref in conflicts[0]['evidence']),2)

    def test_explicit_period_sequence_and_other_company_govern_the_whole_claim(self):
        series='分别实现营业收入100万元、125万元和50万元。'
        for text in ['2029年度、2028年度和2030年1-6月，发行人'+series,
                     '2028年度、2029年度和2030年1-6月，另一家能源有限公司，'+series]:
            with self.subTest(text=text):
                self.prepare_series([text])
                self.assertFalse(any(g.get('reason')=='current_income_series' for g in self.items))

    def test_profit_share_margin_and_average_returns_bind_original_formula_and_taxonomy(self):
        p1='报告期内，发行人净利润分别为10万元、25万元及5万元；归属母公司所有者的净利润为8万元、20万元和4万元；营业毛利率分别为25%、20%和10%；平均总资产收益率分别为5%、10%及2%；加权平均净资产收益率分别为10%、20%及4%。'
        p2='2028年度、2029年度及2030年1-6月，营业外收入占净利润的比例分别为20%、4%及20%。'
        out=self.prepare_series([p1,p2])
        for expected in ['净利润为8万元','归属于母公司所有者的净利润为7万元','营业毛利率为20%',
                         '平均总资产收益率为3%','加权平均净资产收益率为5%','营业外收入占净利润的比例为25%']:
            self.assertIn(expected,out)
        self.assertTrue(self.write_and_verify()['ok'])
        ops=[op for op in self.ops if '平均总资产收益率为3%' in op['new']]
        self.assertEqual(len(ops),1)
        ops[0]['evidence']=[]
        (self.root/self.paths['plan']).write_text(json.dumps({'operations':self.ops}),encoding='utf-8')
        self.assertFalse(verify(self.root,self.root/'clean.docx')['ok'])
        no_formula=self.prepare_series([p1],formulas=False)
        self.assertNotIn('加权平均净资产收益率为5%',no_formula)

    def test_grouped_percentages_require_complete_three_digit_groups(self):
        from bondbuddy_file_authoring.direct_income_series import parse
        prefix='营业外收入占净利润的比例分别为20%、4%及'
        keys={'营业外收入','净利润'}
        for sample in ['2,034.00%','12,032,034.00%']:
            with self.subTest(sample=sample):
                self.assertEqual(parse(prefix+sample,self.issuer,keys)[1][-1],(sample[:-1],'%'))
        self.assertIsNone(parse(prefix+'12,34%',self.issuer,keys))

    def test_income_scope_and_condition_follow_clauses(self):
        periods='2028年度、2029年度和2030年1-6月，'
        values='营业收入分别为100万元、125万元和50万元'
        for paragraph,expected in [
                (periods+'假设收购按期完成，发行人'+values+'。',False),
                (periods+'假设项目按期完工，收入将增长；根据发行人合并利润表，发行人'+values+'。',True),
                (periods+'假设项目按期完工，收入将增长；发行人'+values+'。',False),
                (periods+'假设项目按期完工，收入将增长；根据发行人备考合并利润表，发行人'+values+'。',False),
                (periods+'子公司云江能源有限公司经营业绩如下；'+values+'。',False),
                (periods+'发行人'+values+'，预计未来仍有增长。',True),
                (periods+'子公司云江能源有限公司经营业绩待确认；发行人'+values+'。',True)]:
            with self.subTest(paragraph=paragraph):
                self.prepare_series([paragraph])
                self.assertEqual(any(g.get('reason')=='current_income_series' for g in self.items),expected)
                location=next((g['location'] for g in self.items if g.get('old')==paragraph),None)
                self.assertEqual(any(op['location']==location and '营业收入为80万元' in op['new']
                                     for op in self.ops),expected)
                self.write_and_verify()
                lines=[p.text for p in Document(self.root/'clean.docx').paragraphs]
                self.assertEqual(any('营业收入为80万元' in line for line in lines),expected)
