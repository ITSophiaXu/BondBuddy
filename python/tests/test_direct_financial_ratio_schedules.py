import hashlib
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER, grid


class RollingRatioSchedules(unittest.TestCase):
    def job(self, *, formula='营业总收入/应收账款平均余额', owner=ISSUER, latest='1.00',
            paragraph=None, other_caption=False, reverse_period=False, summary=False, summary_foreign=False,
            cash_owner=ISSUER, earnings=None, before_caption=None, after_caption=None, enclosing_owner=None, servicing=None,
            service_formulas=False):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        d=Document()
        d.add_paragraph(ISSUER)
        d.add_paragraph('本募集说明书中财务数据均为合并口径。')
        balance=[('应收账款','12','8','16'),('存货','30','10','50'),('流动资产合计','40','30','54'),
                 ('流动负债合计','20','15','18'),('资产总计','80','100','90'),('负债合计','20','25','27')]
        profit=[('营业总收入','10','12','24'),('营业收入','10','12','24'),('营业成本','8','9','24')]
        cash=[('经营活动产生的现金流量净额','4','7','9')]
        if servicing is not None:
            cash.extend((label,'1','1',value) for label,value in servicing)
        if earnings is not None:
            profit.extend([('净利润','5','6','8'),('财务费用','9','4','12'),('利息费用','5','3','7'),
                           ('利润总额','6','6','5')])
            expression='利润总额+计入财务费用的利息支出+固定资产折旧+无形资产摊销+长期待摊费用摊销'
        for title,rows,axis in [('资产负债表',balance,['2038年6月末','2037年末']),
                                ('利润表',profit,['2038年1-6月','2037年度']),
                                ('现金流量表',cash,['2038年1-6月','2037年度'])]:
            d.add_paragraph('表1-1 发行人合并'+title)
            d.add_paragraph('单位：万元')
            grid(d,[['项目',*axis],*[[k,old,prior] for k,old,prior,_ in rows]])
        if summary:
            d.add_paragraph('2038年1-6月，发行人合并报表范围无变化。')
            d.add_paragraph('四、最近两年及一期主要财务指标')
            d.add_paragraph('表1-3 '+('担保人' if summary_foreign else '')+'合并报表口径主要财务指标')
            d.add_paragraph('单位：万元')
            self.m=grid(d,[['主要财务指标','2038年6月末','2037年末'],['总资产','80','100'],['总负债','20','25'],
                           ['主要财务指标','2038年1-6月','2037年度'],['营业收入','10','12'],['流动比率','2.00','2.00'],
                           ['资产负债率（%）','25.00','25.00'],['应收账款周转率',latest,'1.30'],
                           ['经营活动产生的现金流量净额','4','7']]+
                        ([['EBITDA','15.00','18.00']] if earnings is not None else [])+
                        ([['贷款偿还率（%）','98.00','99.00'],['利息偿还率（%）','99.00','99.00']] if servicing is not None else []))
            d.add_paragraph('注：上述各指标的具体计算公式如下：')
            for j,right in enumerate(['流动比率=流动资产/流动负债','资产负债率=负债总额/资产总额','应收账款周转率='+formula],1):
                d.add_paragraph(f'{j}.'+right)
            if earnings is not None:
                d.add_paragraph('EBITDA='+expression)
            if service_formulas:
                d.add_paragraph('贷款偿还率=本期实际偿还贷款本金/本期应偿还贷款本金×100%')
                d.add_paragraph('利息偿还率=本期实际支付利息/本期应支付利息×100%')
        if enclosing_owner:
            d.add_heading(enclosing_owner,level=1)
            d.add_heading('营运能力分析',level=2)
        if before_caption:
            d.add_paragraph(before_caption)
        d.add_paragraph('表2-1 '+('其他主体投资有限公司' if other_caption else '发行人')+'营运能力指标')
        if after_caption:
            d.add_paragraph(after_caption)
        self.t=grid(d,[['项目','2038年1-6月','2037年度'],['营业收入（万元）','10.00','12.00'],
                       ['应收账款周转率',latest,'1.30'],['存货周转率','0.40','0.78']])
        d.add_paragraph('注：')
        d.add_paragraph('1.应收账款周转率='+formula)
        d.add_paragraph('2.存货周转率=营业成本/存货平均余额')
        self.original=paragraph or ('2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00，2037年项目正常经营。'
                                    '原有关于回款政策的说明。')
        p=d.add_paragraph(self.original)
        self.p=list(d.element.body).index(p._p)
        d.add_paragraph('表3-1 发行人偿债能力指标')
        if earnings is not None:
            d.add_paragraph('单位：万元')
        solvency=[['项目','2038年6月末','2037年末'],['流动比率（倍）','2.00','2.00'],
                       ['速动比率（倍）','0.50','1.33'],['资产负债率（%）','25.00','25.00'],
                       [earnings.get('label','EBITDA'),earnings.get('prior','15.00'),'18.00'] if earnings is not None else
                       ['息税折旧摊销前利润','15','18']]
        if earnings and 'assessment' in earnings:
            solvency.append(['EBITDA利息倍数','—','1.82'])
        self.s=grid(d,solvency)
        d.add_paragraph('注：')
        for expr in ['流动比率=流动资产/流动负债','速动比率=（流动资产-存货）/流动负债','资产负债率=负债总额/资产总额×100%']:
            d.add_paragraph(expr)
        if earnings is not None:
            d.add_paragraph('EBITDA='+earnings.get('formula',expression))
            if 'assessment' in earnings:
                d.add_paragraph('EBITDA利息保障倍数=息税折旧摊销前利润/（资本化利息+计入财务费用的利息支出）')
                d.add_heading(earnings.get('assessment_heading','（二）长期偿债能力分析'),level=2)
                self.assessment=earnings['assessment']
                assessment=d.add_paragraph(self.assessment)
                self.assessment_pos=list(d.element.body).index(assessment._p)
        book=Workbook()
        book.remove(book.active)
        for title,rows,date,colnames in [('资产负债表',balance,'2038年9月末',['期末余额','年初余额']),
                                        ('利润表',profit,'2038年1-9月',['本期金额','上期金额']),
                                        ('现金流量表',cash,'2038年1-9月',['本期金额','上期金额'])]:
            sheet=book.create_sheet('合并'+title)
            sheet.append([sheet.title])
            sheet.append(['编制单位：'+(cash_owner if title=='现金流量表' else owner),date,'单位：元'])
            if earnings is not None and title!='资产负债表':
                colnames=['2038年1-9月','2037年1-9月']
            sheet.append(['项目',*(colnames[::-1] if reverse_period else colnames)])
            for label,_,prior,end in rows:
                comparison=None if earnings is not None and label=='利润总额' else int(prior)*10000
                sheet.append([label,int(end)*10000,comparison])
            if earnings and title=='现金流量表':
                for label,value in earnings.get('independent_operands',()):
                    sheet.append([label,value,None])
        files=[]
        entries=[('base.docx','historical',d),('book.xlsx','interimFinancial',book)]
        if earnings is not None:
            notes=Document()
            notes.add_paragraph(ISSUER+'2038年1-9月财务报表附注')
            notes.add_paragraph('一、合并财务报表项目附注')
            notes.add_paragraph('除另有说明者外，金额单位为人民币万元。')
            if earnings.get('definition'):
                notes.add_paragraph(earnings['definition'])
            notes.add_paragraph('（一）财务费用')
            grid(notes,[['项目','本期金额','上期金额'],['利息支出','7','3'],['合计','12','4']])
            notes.add_paragraph('（二）现金流量表补充资料')
            notes.add_paragraph('1、现金流量表补充资料')
            grid(notes,[['项目','本期金额','上期金额'],['净利润','8',earnings.get('comparative','6')],
                        ['经营活动产生的现金流量净额','9','7'],
                        ['固定资产折旧、油气资产折耗、生产性生物资产折旧',earnings.get('cash_depreciation','3'),'2'],
                        ['无形资产摊销','2','1'],['长期待摊费用摊销','1','1']])
            notes.add_paragraph('（三）固定资产')
            notes.add_paragraph('1、固定资产分类列示')
            grid(notes,[['项目','年初余额','本年增加','本年减少','期末余额'],
                        ['四、固定资产折旧合计','10',earnings.get('depreciation','3'),'2','11']])
            entries.append(('note.docx','notes',notes))
        for name,role,doc in entries:
            path=root/name
            doc.save(path)
            files.append(dict(path=name,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2038-06-30',scope='consolidated'),dict(end='2037-12-31',scope='consolidated')]
        files[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='e'*64,baseline_path='base.docx',baseline_sha256=files[0]['sha256'],materials=files,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                      dict(end='2038-09-30',scope='consolidated'),dict(end='2037-12-31',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        self.root,self.paths=root,paths
        self.ops=json.loads((root/paths['plan']).read_bytes())['operations']
        ledger=json.loads((root/paths['ledger']).read_bytes())
        self.items,self.issues=ledger['obligations'],ledger['source_issues']
        return {op['location']:op for op in self.ops}

    def test_debt_service_rates_use_actual_and_due_for_the_same_period(self):
        for operands,terms,formulas in [
                ([],('实际偿还贷款本金','应偿还贷款本金','实际支付利息','应支付利息','待核实'),False),
                ([('本期实际偿还贷款本金',8),('本期应偿还贷款本金',10),
                  ('本期实际支付利息',0),('本期应支付利息',0)],('80.00%','分母为零','不适用'),False),
                ([('本期实际偿还贷款本金',98),('本期应偿还贷款本金',100),
                  ('本期实际支付利息',99),('本期应支付利息',100)],('98.00%','99.00%'),True)]:
            with self.subTest(operands=operands):
                self.job(summary=True,servicing=operands,service_formulas=formulas)
                clean=self.root/'clean.docx'
                apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',clean,'Synthetic QA',self.ops)
                verified=verify(self.root,clean)
                self.assertTrue(verified['ok'],verified['issues'])
                explanation=next((p.text for p in Document(clean).paragraphs if '本表贷款偿还率' in p.text),'')
                for term in terms:
                    self.assertIn(term,explanation)
                if not operands:
                    self.assertIn(explanation,[entry.get('disclosure') for entry in verified['pending']])

    def test_computes_dated_ratios_and_updates_the_same_statement_in_prose(self):
        plan=self.job()
        for table,row,value in [(self.t,1,'24.00'),(self.t,2,'2.00'),(self.t,3,'0.80'),
                                (self.s,1,'3.00'),(self.s,2,'0.22'),(self.s,3,'30.00')]:
            self.assertEqual(plan[f'docx/t/{table}/{row}/1']['new'],value)
        self.assertIn('原2038-06-30列示15',plan[f'docx/t/{self.s}/4/1']['new'])
        self.assertIn('2038年9月末',plan[f'docx/t/{self.s}/0/1']['new'])
        self.assertIn('应收账款周转率为2.00',plan[f'docx/p/{self.p}']['new'])
        self.assertFalse(any(op['location'].startswith(f'docx/t/{self.t}/') and op['location'].endswith('/2') for op in self.ops))
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        self.assertIn(self.original,[p.text for p in Document(self.root/'clean.docx').paragraphs])
        selected=plan[f'docx/t/{self.t}/2/1']
        selected['evidence']=[]
        (self.root/self.paths['plan']).write_text(json.dumps(dict(operations=self.ops)),encoding='utf-8')
        self.assertFalse(verify(self.root,'clean.docx')['ok'])

    def test_false_formula_subject_history_or_other_subject_prose_cannot_supply_a_ratio(self):
        for kwargs in [dict(formula='营业收入/当期应收账款'),dict(owner='星海共同投资有限公司'),
                       dict(latest='7.50'),dict(other_caption=True),dict(reverse_period=True),
                       dict(paragraph='子公司秋田投资有限公司经营情况如下；应收账款周转率分别为1.30和1.00。'),
                       dict(paragraph='2038年1-6月、2037年度，发行人应收账款周转率分别为1.30和1.00。'),
                       dict(paragraph='假设公司提前收款，发行人应收账款周转率分别为1.30和1.00。')]:
            with self.subTest(kwargs=kwargs):
                plan=self.job(**kwargs)
                op=plan.get(f'docx/p/{self.p}')
                self.assertFalse(op and '应收账款周转率为2.00' in op['new'])
                if 'paragraph' not in kwargs:
                    op=plan.get(f'docx/t/{self.t}/2/1')
                    self.assertFalse(op and op['new']=='2.00')

    def test_summary_reconciles_both_physical_headers_and_preserves_a_named_guarantor(self):
        edits=self.job(summary=True)
        loc=f'docx/t/{self.m}'
        for r,v in enumerate(['2038年9月末','90','27','2038年1-9月','24','3.00','30.00','2.00','9']):
            self.assertEqual(edits[f'{loc}/{r}/1']['new'],v)
        self.assertFalse(any(op['location'].startswith(loc+'/') and op['location'].endswith('/2') for op in self.ops))
        edits=self.job(summary=True,summary_foreign=True)
        self.assertFalse(any(i.get('ratio_schedule') and i['location'].startswith(f'docx/t/{self.m}/') for i in self.items))
        edits=self.job(summary=True,cash_owner='晨星担保有限公司')
        self.assertIn('本期未核实',edits[f'docx/t/{self.m}/8/1']['new'])

    def test_adjacent_basis_currency_and_enclosing_legal_person_control_each_schedule(self):
        for kwargs in [dict(before_caption='本表仅列发行人母公司口径'),dict(after_caption='本表仅列发行人母公司口径。'),
                       dict(before_caption='单位：美元。'),dict(after_caption='单位：万元（币种为港币）'),
                       dict(before_caption='编制单位：海城顾问有限公司。'),dict(enclosing_owner='海城顾问有限公司'),
                       dict(before_caption='编制主体：甲方。'),dict(before_caption='本表不采用合并口径。'),
                       dict(before_caption='本表为发行人合并口径',after_caption='报表口径：母公司')]:
            with self.subTest(kwargs=kwargs):
                ops=self.job(**kwargs)
                self.assertFalse(any(i.get('ratio_schedule') and i['location'].startswith(f'docx/t/{self.t}/') for i in self.items))
                self.assertFalse(any(op['location']==f'docx/p/{self.p}' and '应收账款周转率为2.00' in op['new'] for op in ops.values()))
        ops=self.job(before_caption='本表为发行人合并口径。',after_caption='单位为人民币万元。',enclosing_owner=ISSUER)
        self.assertEqual(ops[f'docx/t/{self.t}/2/1']['new'],'2.00')

    def test_debt_breakdown_requires_independent_total_and_nonoverlapping_classes(self):
        from bondbuddy_file_authoring.direct_component_note import AmbiguousNote
        from bondbuddy_file_authoring.direct_financial_metric_debt import by_financing_type
        src=SimpleNamespace(issuer=ISSUER,cell=lambda t,r,c:f'base#t/{r}/{c}',para=lambda p:f'base#p/{p}')
        rows=[['项目','2040年6月末'],['','金额'],['银行借款','12.00'],['公司债券','9.00'],
              ['融资租赁','4.00'],['合计','25.00']]
        tables=[(dict(rows=rows),'interest','元',{},[(1,'发行人的有息负债分类')])]
        totals={'bank':(Decimal(14),['bill-A']),'公司债券':(Decimal(11),['bill-B']),
                'lease':(Decimal(7),['lease-C'])}
        _,value,refs=by_financing_type(src,tables,'2040-06-30',Decimal(25),totals)
        self.assertEqual(value,32)
        self.assertEqual(refs,{'bill-A','bill-B','lease-C'})
        with self.assertRaises(AmbiguousNote):
            by_financing_type(src,tables,'2040-06-30',Decimal(24),totals)
        rows[3][0]='银行借款'
        with self.assertRaises(AmbiguousNote):
            by_financing_type(src,tables,'2040-06-30',Decimal(25),totals)

    def test_ebitda_requires_two_dated_disclosures_comparatives_and_depreciation_rollforward(self):
        edits=self.job(summary=True,earnings={})
        locations={f'docx/t/{self.m}/9/1',f'docx/t/{self.s}/4/1'}
        self.assertEqual({edits[loc]['new'] for loc in locations},{'18.00'})
        self.assertEqual({g['location'] for g in self.issues if g['reason']=='historical_ebitda_components_unverified'},locations)
        for conflict in [dict(comparative='8'),dict(depreciation='4'),dict(cash_depreciation='4'),
                         dict(prior='19.00'),dict(formula='利润总额+利息支出'),dict(label='EBITDA（%）')]:
            with self.subTest(conflict=conflict):
                edits=self.job(summary=True,earnings=conflict)
                for loc in locations:
                    self.assertIn('本期未核实',edits[loc]['new'])

    def test_ebitda_dates_each_note_operand_in_both_published_tables(self):
        labels=('固定资产折旧、油气资产折耗、生产性生物资产折旧','无形资产摊销','长期待摊费用摊销')
        definition='本节“本期”指2038年1-6月，“上期”指2037年1-6月。'
        independent=list(zip(labels,(30000,20000,10000)))
        contradictory=[*independent,(labels[1],23000)]
        for rows,missing in (([],set(labels)),(independent[:1],set(labels[1:])),(independent,set()),
                             (contradictory,{labels[1]})):
            with self.subTest(rows=rows):
                ops=self.job(summary=True,earnings=dict(definition=definition,independent_operands=rows))
                for table,r in ((self.m,9),(self.s,4)):
                    self.assertEqual(ops[f'docx/t/{table}/{r}/1']['new'],
                                     '本期未核实（原2038-06-30列示15.00）' if missing else '18.00')
                notes=[i for i in self.items if i['reason']=='ebitda_operand_period']
                self.assertEqual(len(notes),2 if missing else 0)
                apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.ops)
                result=verify(self.root,'clean.docx')
                self.assertTrue(result['ok'],result['issues'])
                gaps={p['id']:p.get('disclosure') for p in result['pending']}
                lines=[p.text for p in Document(self.root/'clean.docx').paragraphs]
                for i in notes:
                    self.assertEqual(lines[lines.index(i['old'])+1],gaps[i['id']])
                    self.assertEqual({k for k in labels if k in gaps[i['id']]},missing)
                    for term in ('EBITDA','暂算','2038年1-6月','待核','利润总额','利息费用','180,000.00元'):
                        self.assertIn(term,gaps[i['id']])

    def test_historical_coverage_conclusion_is_scoped_in_its_original_paragraph(self):
        source='上年发行人EBITDA利息倍数为1.82。报告期内，发行人利息保障倍数保持稳定，利润可覆盖债务利息。'
        config=dict(assessment=source,definition='本节“本期”指2038年1-6月。')
        ops=self.job(summary=True,earnings=config)
        loc=f'docx/p/{self.assessment_pos}'
        self.assertIn(loc,ops)
        historical=next(o for o in self.ops if o['location']==loc and o['kind']=='replace')
        self.assertIn('原稿',historical['new'])
        self.assertIn(source.split('。')[0],historical['new'])
        self.assertIn('2038-09-30',historical['new'])
        self.assertIn('资本化利息',historical['new'])
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.ops)
        result=verify(self.root,'clean.docx')
        self.assertTrue(result['ok'],result['issues'])
        self.assertIn(historical['new'],[p.text for p in Document(self.root/'clean.docx').paragraphs])
        self.assertTrue(any(p.get('disclosure') and '资本化利息' in p['disclosure'] for p in result['pending']))
        for line in ('报告期内，若发行人EBITDA利息保障倍数下降，债权人有权要求立即清偿。',
                     '2037年度，发行人EBITDA利息保障倍数为1.82，发行人能够覆盖债务利息。'):
            ops=self.job(summary=True,earnings={**config,'assessment':line})
            self.assertNotIn(f'docx/p/{self.assessment_pos}',ops)
        ops=self.job(summary=True,earnings={**config,'assessment_heading':'担保方偿债能力分析'})
        self.assertNotIn(f'docx/p/{self.assessment_pos}',ops)
