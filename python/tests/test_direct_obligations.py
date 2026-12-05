import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from copy import deepcopy

from docx import Document
from openpyxl import Workbook


def grid(doc, rows):
    table = doc.add_table(rows=0, cols=len(rows[0]))
    for row in rows:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = value
    return table


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


class DisclosureObligations(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        issuer = '合成蓝石实业有限公司'
        self.issuer = issuer
        doc = Document()
        doc.add_paragraph(issuer)
        for title in ('合并资产负债表', '合并资产负债表（摘录）'):
            doc.add_paragraph(title)
            doc.add_paragraph('单位：万元')
            grid(doc, [('项目','2030年6月末'), ('短期借款','7.00'), ('流动资产合计','40.00')])
        doc.add_paragraph('合并有息债务明细')
        doc.add_paragraph('单位：万元')
        grid(doc, [('项目','2030年6月末'),('甲类融资','2.00'),('合计','2.00')])
        doc.add_paragraph('截至2030年6月末，合并短期借款为7.00万元，需关注还款安排。')
        doc.save(self.root/'baseline.docx')
        wb = Workbook()
        sheet = wb.active
        sheet.title = '合并资产负债表'
        for row in ([issuer], ['单位：元'], ['项目','2030年9月末','2030年6月末'],
                    ['短期借款',85000,70000], ['流动资产合计',421000,400000]):
            sheet.append(row)
        wb.save(self.root/'statement.xlsx')
        notes = Document()
        for s in (issuer, '合并有息债务明细', '单位：元'):
            notes.add_paragraph(s)
        grid(notes,[('项目','2030年9月末','2030年6月末'),('甲类融资','25000','20000'),
                    ('乙类融资','16000','0'),('合计','41000','20000')])
        notes.save(self.root/'notes.docx')
        (self.root/'knowledge.md').write_text('披露有息债务构成及短期借款偿付安排。',encoding='utf-8')
        def period(end):
            return dict(start='2030-01-01',end=end,period_kind='interim',scope='consolidated',status='user_asserted')
        def material(name,role):
            return dict(path=name,role=role,sha256=hashlib.sha256((self.root/name).read_bytes()).hexdigest())
        baseline=material('baseline.docx','historical')
        baseline.update(editing_baseline=True, source_information=dict(issuer_name=issuer,relation='same_issuer',
                                                                      reporting_periods=[period('2030-06-30')]))
        self.data=dict(input_hash='a'*64,baseline_sha256=baseline['sha256'],baseline_path='baseline.docx',
                       source_reporting_periods=[period('2030-06-30')],
                       target=dict(issuer_name=issuer,details=dict(target_reporting_periods=[period('2030-09-30')])),
                       materials=[baseline,material('statement.xlsx','financial'),material('notes.docx','notes')],
                       knowledge=[dict(local_path='knowledge.md',sha256=material('knowledge.md','unused')['sha256'])])
        dump(self.root/'input.json',self.data)

    def prepare(self):
        from bondbuddy_file_authoring.direct_obligations import prepare
        result=prepare(self.root)
        return {key:json.loads((self.root/result[key]).read_text(encoding='utf-8')) for key in ('ledger','plan','groups')}

    def test_cash_outflow_subtotal_preserves_activity_direction_and_scope(self):
        from openpyxl import load_workbook
        doc=Document(self.root/'baseline.docx')
        wb=load_workbook(self.root/'statement.xlsx')
        for scope,old,outflow in [('合并','30.00',47),('母公司','10.00',19)]:
            title=scope+'现金流量表'
            doc.add_paragraph('发行人'+title)
            doc.add_paragraph('单位：万元')
            grid(doc,[['项目','2030年1-6月'],['经营活动产生的现金流出小计',old],
                      ['经营活动产生的现金流量净额','5.00'],['一、经营活动产生的现金流量：',''],
                      ['收到的其他与经营活动有关的现金','2.31'],['取得投资收益所收到的现金','1.27'],
                      ['投资支付的现金等其他现金流出','9.01']])
            sheet=wb.create_sheet(title)
            for row in [[title],['编制单位：'+self.issuer,'2030年1-9月','单位：万元'],
                        ['项目','本期金额','上期金额'],['经营活动现金流入小计',outflow+7,80],
                        ['经营活动现金流出小计',outflow,70],['经营活动产生的现金流量净额',7,10],
                        ['投资活动现金流出小计',12,11],['收到其他与经营活动有关的现金',outflow+1,8],
                        ['取得投资收益收到的现金',outflow+2,3],['投资支付的现金',9.99,13]]:
                sheet.append(row)
        doc.save(self.root/'baseline.docx')
        wb.save(self.root/'statement.xlsx')
        wb.close()
        for m in self.data['materials']:
            m['sha256']=hashlib.sha256((self.root/m['path']).read_bytes()).hexdigest()
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']
        for dates in [self.data['source_reporting_periods'],self.data['target']['details']['target_reporting_periods']]:
            dates.append({**dates[0],'scope':'parent'})
        dump(self.root/'input.json',self.data)
        ops=self.prepare()['plan']['operations']
        self.assertEqual([(o['old'],o['new']) for o in ops if o['old'] in ('30.00','10.00')],
                         [('30.00','47.00'),('10.00','19.00')])
        self.assertEqual([o['new'] for o in ops if o['old']=='2.31'],['48.00','20.00'])
        self.assertEqual([o['new'] for o in ops if o['old']=='1.27'],['49.00','21.00'])
        self.assertFalse(any(o['old']=='9.01' and o['new']=='9.99' for o in ops))
        titles={o['location'].rsplit('/',2)[0]+'/3/1' for o in ops if o['old']=='2.31'}
        self.assertFalse(any(o['location'] in titles for o in ops))

    def test_repeated_facts_target_units_debt_details_and_source_only_row(self):
        result=self.prepare()
        ops=result['plan']['operations']
        self.assertEqual(len([op for op in ops if op['old']=='7.00' and op['new']=='8.50']),2)
        self.assertEqual(len([op for op in ops if op['old']=='40.00' and op['new']=='42.10']),2)
        self.assertTrue(any(op['old']=='2.00' and op['new']=='4.10' for op in ops))
        self.assertTrue(any(op['old']=='2.00' and op['new']=='2.50' for op in ops))
        self.assertTrue(any(op.get('cells')==['乙类融资','1.60'] and op['kind']=='insert_row' for op in ops))
        self.assertTrue(all(op['evidence'] and op['obligation_id'] for op in ops))
        narratives=[g for g in result['ledger']['obligations'] if '还款安排' in g['old']]
        self.assertEqual(len(narratives),1)
        self.assertTrue(any(ref.startswith('knowledge.md#') for ref in narratives[0]['evidence']))
        self.assertTrue(narratives[0]['fact_bindings'])

    def test_verifier_rejects_stale_output_even_if_the_author_reports_completion(self):
        from bondbuddy_file_authoring.direct_obligations import verify
        result=self.prepare()
        dump(self.root/'response.json',{'operations':result['plan']['operations']})
        report=verify(self.root,self.root/'baseline.docx',self.root/'response.json')
        self.assertFalse(report['ok'])
        self.assertGreaterEqual(len(report['issues']),5)

    def test_delivery_source_locations_keep_formula_identity_and_checked_table_labels(self):
        from openpyxl import load_workbook
        from bondbuddy_file_authoring.direct_obligations import verify
        from bondbuddy_file_authoring.direct_protection import apply_protected_edits
        book=load_workbook(self.root/'statement.xlsx')
        book.active.append(['租赁费用','#DIV/0!',None])
        book.save(self.root/'statement.xlsx')
        book.close()
        doc=Document(self.root/'baseline.docx')
        row=doc.tables[0].add_row()
        row.cells[0].text='待核对的材料款'
        row.cells[1].text='78.00'
        doc.save(self.root/'baseline.docx')
        for material in self.data['materials']:
            material['sha256']=hashlib.sha256((self.root/material['path']).read_bytes()).hexdigest()
        self.data['materials'][1]['filename']='合成财务报表.xlsx'
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']
        dump(self.root/'input.json',self.data)
        result=self.prepare()
        plan=result['plan']['operations']
        response=self.root/'signed.json'
        dump(response,dict(operations=plan))
        clean=self.root/'clean.docx'
        apply_protected_edits(self.root/'baseline.docx',self.root/'tracked.docx',clean,'测试',plan)
        check=verify(self.root,clean,response)
        self.assertTrue(check['ok'],check['issues'])
        formula,=[s for s in check['source_issues'] if s['reason']=='financial_source_formula_error']
        self.assertEqual((formula['key'],formula['error'],formula['period']),('租赁费用','#DIV/0!','2030-09-30'))
        self.assertEqual(formula['source_display'],'《合成财务报表.xlsx》工作表“合并资产负债表” B6')
        gap=next(p for p in check['pending'] if '待核对的材料款' in p['display_location'])
        self.assertIn('第4行第2列',gap['display_location'])
        self.assertIn('2030年9月末',gap['display_location'])

    def test_debt_principal_reconciliation_requires_a_resolved_replacement(self):
        from bondbuddy_file_authoring.direct_debt_disclosures import _emit
        from bondbuddy_file_authoring.direct_obligations import Builder
        for reason,new,expected in [
                ('debt_component_period_unverified','逐笔余额所属期仍待核实','generic_debt_value_superseded'),
                ('issuer_debt_perimeter_unverified','纳入范围仍待核实','generic_debt_value_superseded'),
                ('balance','70','interest_bearing_principal_reconciled')]:
            with self.subTest(reason=reason):
                builder=Builder({},None,[],{}, {})
                loc='docx/t/4/2/1'
                builder.add('ready','table_cell',loc,'40','generic_balance',refs=['账表'],new='75')
                _emit(builder,'debt_overall',loc,'40',new,['明细'],reason)
                self.assertEqual([s['reason'] for s in builder.limits],[expected])
                self.assertEqual(builder.operations[0]['new'],new)

    def test_completed_word_and_stale_narrative_have_different_verdicts(self):
        from bondbuddy_file_authoring.direct_obligations import verify
        from docx.oxml.ns import qn
        from docx.table import _Cell
        from docx.text.paragraph import Paragraph
        result=self.prepare()
        original=Document(self.root/'baseline.docx')
        word=list(original.element.body)
        inserts=[]
        for op in result['plan']['operations']:
            if op['kind']=='insert_after':
                continue
            _,kind,idx,r,c=op['location'].split('/')
            table=word[int(idx)]
            row=table.findall(qn('w:tr'))[int(r)]
            if op['kind']=='insert_row':
                inserts.append((row,op['cells']))
            else:
                _Cell(row.tc_lst[int(c)],original).text=op['new']
        for row,values in inserts:
            copied=deepcopy(row)
            for idx,value in enumerate(values):
                _Cell(copied.tc_lst[idx],original).text=value
            row.addnext(copied)
        narrative=next(op for op in result['plan']['operations'] if op['kind']=='insert_after')
        anchor=Paragraph(word[int(narrative['location'].split('/')[-1])],original)
        p=original.add_paragraph()
        anchor._p.addnext(p._p)
        for updated,valid in [(narrative['new'],True),(narrative['new'].replace('8.50','7.00'),False)]:
            p.text=updated
            original.save(self.root/'final.docx')
            dump(self.root/'response.json',{'operations':result['plan']['operations']})
            report=verify(self.root,self.root/'final.docx',self.root/'response.json')
            self.assertEqual(report['ok'],valid,report['issues'])

    def test_conflicting_physical_sources_remain_open(self):
        from openpyxl import load_workbook
        wb=load_workbook(self.root/'statement.xlsx')
        wb.active['B4']=92000
        wb.save(self.root/'conflict.xlsx')
        wb.close()
        self.data['materials'].append(dict(path='conflict.xlsx',role='financial',
            sha256=hashlib.sha256((self.root/'conflict.xlsx').read_bytes()).hexdigest()))
        dump(self.root/'input.json',self.data)
        result=self.prepare()
        self.assertFalse(any(op['old']=='7.00' for op in result['plan']['operations']))
        groups=[g for g in result['groups']['groups'] if g['old']=='7.00']
        self.assertEqual(len(groups),2)
        self.assertTrue(all(len(g['facts'])==2 for g in groups))

    def test_disclosure_knowledge_uses_local_subsidies_and_profit_for_the_same_period(self):
        from openpyxl import load_workbook
        from bondbuddy_file_authoring.direct_obligations_subsidy import verifies
        doc=Document(self.root/'baseline.docx')
        doc.add_paragraph('发行人为地方国有企业，主营业务包括市政基础设施建设。')
        doc.add_paragraph('公司对地方政府补贴存在一定盈利依赖风险。')
        doc.save(self.root/'baseline.docx')
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256((self.root/'baseline.docx').read_bytes()).hexdigest()
        book=load_workbook(self.root/'statement.xlsx')
        sheet=book.create_sheet('合并利润表')
        for row in ([self.issuer],['单位：元'],['项目','2030年1-9月'],['净利润',40000],['其他收益',99999]):
            sheet.append(row)
        book.save(self.root/'statement.xlsx')
        self.data['materials'][1]['sha256']=hashlib.sha256((self.root/'statement.xlsx').read_bytes()).hexdigest()
        rule='地方国有企业应披露地方政府补贴金额及占同期净利润的比例和占比，并说明风险。'
        (self.root/'knowledge.md').write_text(rule,encoding='utf-8')
        self.data['knowledge'][0]['sha256']=hashlib.sha256(rule.encode()).hexdigest()
        dump(self.root/'input.json',self.data)
        gap=[g for g in self.prepare()['ledger']['obligations'] if g['kind'].startswith('knowledge_disclosure')]
        self.assertEqual([g['kind'] for g in gap],['knowledge_disclosure_gap'])
        sheet.append(['地方政府补贴',12000])
        book.save(self.root/'statement.xlsx')
        book.close()
        self.data['materials'][1]['sha256']=hashlib.sha256((self.root/'statement.xlsx').read_bytes()).hexdigest()
        dump(self.root/'input.json',self.data)
        group=next(g for g in self.prepare()['groups']['groups'] if g['kind']=='knowledge_disclosure')
        self.assertEqual(group['calculations'][0]['share_percent'],'30')
        actual='2030年1-9月，地方政府补贴为1.20万元，占同期净利润的30.00%；补贴持续性存在不确定性。'
        self.assertTrue(verifies(group,actual))
        self.assertFalse(verifies(group,actual.replace('30.00%','29.99%')))
        self.assertFalse(verifies(group,actual.replace('1.20万元','9.99万元')))

    def test_ratios_use_unique_historically_reconciled_denominator(self):
        doc=Document(self.root/'baseline.docx')
        doc.add_paragraph('合并有息债务明细')
        doc.add_paragraph('单位：万元')
        grid(doc,[('类别','2030年6月末','2030年6月末占比'),('甲类融资','2.00','100.00%'),
                  ('乙类融资','0.00','0.00%'),('合计','2.00','100.00%')])
        table=doc.tables[-1]
        # A nontrivial historical ratio is required to identify the denominator.
        table.cell(1,1).text='1.50'
        table.cell(1,2).text='75.00%'
        table.cell(2,1).text='0.50'
        table.cell(2,2).text='25.00%'
        doc.save(self.root/'baseline.docx')
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256((self.root/'baseline.docx').read_bytes()).hexdigest()
        dump(self.root/'input.json',self.data)
        ops=self.prepare()['plan']['operations']
        self.assertTrue(any(op['old']=='75.00%' and op['new']=='60.98%' for op in ops))

    def test_issuer_and_unrequested_scope_cannot_authorize_amount(self):
        wb=Workbook()
        for ws,name,entity in [(wb.active,'母公司资产负债表',self.issuer),(wb.create_sheet(),'合并资产负债表','合成其他公司')]:
            ws.title=name
            for row in ([entity],['单位：元'],['项目','2030年9月末'],['短期借款',888888]):
                ws.append(row)
        wb.save(self.root/'statement.xlsx')
        self.data['materials'][1]['sha256']=hashlib.sha256((self.root/'statement.xlsx').read_bytes()).hexdigest()
        dump(self.root/'input.json',self.data)
        result=self.prepare()
        self.assertFalse(any(op['old']=='7.00' for op in result['plan']['operations']))
        self.assertTrue(any(item['old']=='7.00' and item['status']=='review' for item in result['ledger']['obligations']))

    def test_ui_dates_with_unconfirmed_scope_require_independent_physical_scope(self):
        windows=[self.data['source_reporting_periods'],self.data['target']['details']['target_reporting_periods']]
        for entries in windows:
            for entry in entries:
                entry.update(scope=None,status='needs_confirmation')
        dump(self.root/'input.json',self.data)
        result=self.prepare()
        proven=[i for i in result['ledger']['obligations'] if i['old']=='7.00' and i.get('expected')=='8.50']
        self.assertEqual(len(proven),2)
        self.assertTrue(all(i['scope']=='consolidated' and any('xlsx/' in key for key in i['evidence']) for i in proven))

    def test_note_flow_definition_does_not_override_balance_as_of_date(self):
        from bondbuddy_file_authoring.direct_source_facts import index_sources
        note=Document()
        note.add_paragraph(self.issuer+'2030年1-9月财务报表附注')
        note.add_paragraph('三、合并财务报表项目附注')
        note.add_paragraph('金额单位为人民币元，“本期”指2030年1-6月。')
        note.add_paragraph('（一）银行存款')
        grid(note,[('项目','期末余额'),('一般存款','12345')])
        note.add_paragraph('（二）营业收入')
        grid(note,[('项目','本期金额'),('主营收入','23456')])
        note.save(self.root/'notes.docx')
        self.data['materials'][2]['sha256']=hashlib.sha256((self.root/'notes.docx').read_bytes()).hexdigest()
        facts,_=index_sources(self.root,self.data,self.issuer)
        values={f['key']:(f['period'],f['period_kind']) for f in facts}
        self.assertEqual(values['一般存款'],('2030-09-30','point'))
        self.assertEqual(values['主营收入'],('2030-06-30','flow'))

    def test_equity_formulas_need_two_independent_reconciliations(self):
        from openpyxl import load_workbook
        from bondbuddy_file_authoring.direct_source_facts import index_sources
        wb=load_workbook(self.root/'statement.xlsx')
        ws=wb.active
        for label,value in [('资产总计',150000),('负债合计',100000),('实收资本',33000),('资本公积',10000),
                            ('减：库存股',1000),('未分配利润',6000),('归属于母公司所有者权益合计','#VALUE!'),
                            ('少数股东权益',2000),('所有者权益合计',1000),('负债和所有者权益总计','#REF!')]:
            ws.append([label,value])
        def reindex():
            wb.save(self.root/'statement.xlsx')
            self.data['materials'][1]['sha256']=hashlib.sha256((self.root/'statement.xlsx').read_bytes()).hexdigest()
            return index_sources(self.root,self.data,self.issuer)
        fs,_=reindex()
        derived={f['key']:f for f in fs if f.get('derivation')=='equity_components_and_net_assets'}
        self.assertEqual({k:v['value'] for k,v in derived.items()},{'归属于母公司所有者权益合计':'48000',
                         '所有者权益合计':'50000','负债和所有者权益总计':'150000'})
        self.assertTrue(all(len(v['operands'])>=6 for v in derived.values()))
        ws['B6']=152000
        fs,issues=reindex()
        wb.close()
        self.assertFalse(any(f.get('derivation') for f in fs))
        self.assertTrue(any(i['reason']=='equity_component_reconciliation_failed' for i in issues))

    def test_existing_historical_amount_is_dated_when_a_partly_verified_column_moves(self):
        doc=Document(self.root/'baseline.docx')
        row=doc.tables[0].add_row()
        row.cells[0].text='未具备本期证据的科目'
        row.cells[1].text='12.34'
        doc.save(self.root/'baseline.docx')
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256((self.root/'baseline.docx').read_bytes()).hexdigest()
        dump(self.root/'input.json',self.data)
        result=self.prepare()
        gap=next(op for op in result['plan']['operations'] if op['old']=='12.34')
        self.assertIn('本期未核实',gap['new'])
        self.assertIn('2030-06-30',gap['new'])
        self.assertIn('12.34',gap['new'])
        limits=result['ledger']['source_issues']
        self.assertTrue(any(gap['obligation_id'] in issue['related_obligations'] and issue['id'].startswith('gap-')
                            for issue in limits))

    def test_scoped_narrative_requires_each_amount_at_its_own_label_and_preserves_creditor_clause(self):
        from bondbuddy_file_authoring.direct_obligations import Facts,OUT
        from bondbuddy_file_authoring.direct_obligations_narrative import verifies
        doc=Document(self.root/'baseline.docx')
        original='截至2030年6月末，合并短期借款为7.00万元，流动资产合计为40.00万元，债权人有权提前要求偿付。'
        doc.add_paragraph(original)
        doc.save(self.root/'baseline.docx')
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256((self.root/'baseline.docx').read_bytes()).hexdigest()
        dump(self.root/'input.json',self.data)
        g=next(g for g in self.prepare()['ledger']['obligations'] if g['old']==original)
        source_index=json.loads((self.root/OUT/'sources.json').read_text(encoding='utf-8'))
        index=Facts(source_index['facts'],self.issuer,source_index['printed_empty'])
        good=g['expected']
        def verify_text(text,evidence=None,action='insert_after'):
            return verifies(g,dict(kind=action,new=text,evidence=g['evidence'] if evidence is None else evidence),text,index)
        self.assertTrue(verify_text(good))
        self.assertFalse(verify_text(good.replace('8.50','999').replace('42.10','8.50').replace('999','42.10')))
        self.assertFalse(verify_text(good,[]))
        self.assertFalse(verify_text(good,[e for e in g['evidence'] if e.startswith('baseline.docx#')]))
        self.assertFalse(verify_text(good,action='replace'))
        self.assertIn('债权人有权提前要求偿付',g['old'])

    def test_reported_ratios_use_format_and_same_denominator_without_a_total(self):
        def make_doc():
            doc=Document(self.root/'baseline.docx')
            doc.add_paragraph('合并融资分布')
            doc.add_paragraph('单位：万元')
            grid(doc,[('项目','2030年6月末金额','2030年6月末占融资余额比例'),
                      ('一般融资','70','70.0%'),('专项融资','30','30.0%')])
            doc.save(self.root/'baseline.docx')
            self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256((self.root/'baseline.docx').read_bytes()).hexdigest()
        make_doc()
        book=Workbook(); ws=book.active;ws.title='合并融资分布'
        for row in ([self.issuer],['单位：万元'],['项目','2030年9月末金额','2030年9月末占融资余额比例'],
                    ['一般融资',80,0.8],['专项融资',20,0.2]):
            ws.append(row)
        for r in (4,5):ws.cell(r,3).number_format='0.0%'
        book.save(self.root/'percent.xlsx');book.close()
        def add_source(name):
            self.data['materials'].append(dict(path=name,role='financial',sha256=hashlib.sha256((self.root/name).read_bytes()).hexdigest()))
            dump(self.root/'input.json',self.data)
        add_source('percent.xlsx')
        def pairs():
            return {(op['old'],op['new']) for op in self.prepare()['plan']['operations']}
        self.assertIn(('70.0%','80.0%'),pairs())
        self.assertIn(('30.0%','20.0%'),pairs())
        other=Document()
        for h in (self.issuer,'合并融资分布','单位：万元'):other.add_paragraph(h)
        grid(other,[('项目','2030年9月末金额','2030年9月末占融资余额比例'),('一般融资','80','79.0%'),('专项融资','20','21.0%')])
        other.save(self.root/'percent.docx');add_source('percent.docx')
        self.assertNotIn(('70.0%','80.0%'),pairs())
