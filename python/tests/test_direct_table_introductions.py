import hashlib
import json
import unittest
from types import SimpleNamespace
from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from bondbuddy_file_authoring.direct_table_introductions import local_date
from bondbuddy_file_authoring.direct_debt_disclosures_source import loan_index
from test_direct_debt_disclosures import p,grid
import test_direct_narrative_closure as fixtures


class TableIntroductions(unittest.TestCase):
    issuer=fixtures.NarrativeClosure.issuer
    setUp=fixtures.NarrativeClosure.setUp
    job=fixtures.NarrativeClosure.job
    material=fixtures.NarrativeClosure.material

    def run_case(self,title='表2-3 发行人短期借款构成',lead='截至2030年6月末，发行人短期借款构成如下：',
                 rows=None,sheet='合并资产负债表',interposed=None,footer=None):
        periods=['2030年6月末','2030年9月末']
        self.job([],[(sheet,[['项目',*periods],['短期借款','15.00','18.00'],['长期借款','71.00','73.00']])])
        doc=Document(self.root/'baseline.docx')
        doc.add_paragraph('本募集说明书财务数据均为合并口径。')
        p=doc.add_paragraph(lead)
        if interposed:doc.add_paragraph(interposed)
        doc.add_paragraph(title)
        doc.add_paragraph('单位：万元')
        entries=rows or [('项目','2030年6月末'),('短期借款','15.00'),('长期借款','71.00')]
        table=doc.add_table(rows=len(entries),cols=len(entries[0]))
        for r,values in enumerate(entries):
            for c,v in enumerate(values):table.cell(r,c).text=v
        if footer:doc.add_paragraph(footer)
        path=self.root/'baseline.docx'
        doc.save(path)
        self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        plan=prepare(self.root)
        ops=json.loads((self.root/plan['plan']).read_bytes())['operations']
        loc=f'docx/p/{doc.element.body.index(p._p)}'
        return ops,loc

    def test_links_the_final_clause_to_the_adjacent_verified_period_column(self):
        lead='截至2028年6月末，发行人另有历史借款。债权人有权提前要求偿付。'
        old=lead+'截至2030年6月末，发行人短期借款构成如下：'
        ops,loc=self.run_case(lead=old)
        edit,=[o for o in ops if o['kind']=='replace' and o['location']==loc]
        self.assertEqual(edit['new'],lead+'截至2030年9月末，发行人短期借款构成如下：')
        base,marked,clean=[self.root/p for p in ('baseline.docx','marked.docx','clean.docx')]
        apply_protected_edits(base,marked,clean,'QA',ops)
        self.assertTrue(verify(self.root,clean)['ok'])
        self.assertEqual(verify_protected_edits(base,marked,clean,'QA',ops)['status'],'passed')

    def test_retains_unrelated_subject_records_forecasts_and_nonadjacent_text(self):
        for options in [dict(lead='截至2030年6月末，担保人短期借款构成如下：'),
                        dict(lead='以下部分专门列示担保人。截至2030年6月末，短期借款构成如下：'),
                        dict(lead='以下金额为母公司口径。截至2030年6月末，短期借款构成如下：'),
                        dict(lead='截至2030年6月末（管理层预测），发行人短期借款构成如下：'),
                        dict(lead='截至2030年6月末或上期末，发行人短期借款构成如下：'),
                        dict(title='表2-3 担保人短期借款构成'),dict(title='表2-3 管理层预测短期借款构成'),
                        dict(lead='截至2030年6月末，发行人固定资产构成如下：'),
                        dict(lead='截至2030年6月末，发行人短期借款违约情况如下：'),
                        dict(lead='截至2030年6月末，发行人短期借款全部来自银行，明细如下：'),
                        dict(interposed='接下来的数据来自另一家公司。'),
                        dict(footer='注：本表数据按管理层预测口径列示。'),
                        dict(rows=[('项目','2030年6月末（管理层预测）'),('短期借款','15.00'),('长期借款','71.00')]),
                        dict(rows=[('项目','2029年6月末'),('短期借款','30.00')])]:
            with self.subTest(**options):
                ops,loc=self.run_case(**options)
                self.assertFalse(any(o['kind']=='replace' and o['location']==loc for o in ops))

    def test_all_bank_claim_covers_unnumbered_contract_with_small_net_and_large_current_portion(self):
        body=[p(0,self.issuer+'2030年1-9月财务报表附注'),p(1,'三、合并财务报表项目注释'),p(2,'金额单位为人民币万元'),
              p(3,'（一）长期借款'),p(4,'1、保证借款'),
              grid(5,[['序号','借款单位','贷款单位','借款余额','一年内到期非流动负债','期末净额'],
                      ['1',self.issuer,'南方银行股份有限公司','100','0','100'],
                      ['',self.issuer,'西江信托有限公司','20.40','20.00','0.40']])]
        control={'长期借款':(1004000,['book#xlsx/balance/D41'])}
        index=loan_index(body,'note.docx',self.issuer,'2030-09-30',control)
        loc=dict(lead=p(1,'截至2030年6月末，长期借款全部为银行借款，明细情况如下：'),scope='consolidated',
                 date='2030-09-30',kinds={'point'},refs=['source'],title='表3-8 截至2030年9月末发行人长期借款明细情况')
        builder=SimpleNamespace(facts=SimpleNamespace(issuer=self.issuer),debt_source_index={
            **index,'contracts':index['long'],'period':'2030-09-30','scope':'consolidated'})
        self.assertIsNone(local_date(builder,loc,'2030-06-30','2030-09-30'))
        self.assertEqual(len(index['long']),2)
        self.assertTrue(index['complete_contract_inventory']['long'])
        self.assertIn('note.docx#docx/t/5/2/2',index['inventory_sources']['long'])

    def test_inventory_rejects_unassigned_party_or_cash_and_contrary_period_but_preserves_cross_page_identity(self):
        prefix=[p(0,self.issuer+'2030年1-9月财务报表附注'),p(1,'三、合并财务报表项目注释'),p(2,'金额单位为人民币万元'),
                p(3,'（一）长期借款'),p(4,'1、保证借款')]
        assets={'长期借款':(1000000,['book#xlsx/balance/D41'])}
        header=['序号','借款单位','贷款单位','借款余额','一年内到期非流动负债','期末净额','担保方式']
        main=grid(5,[header,['1',self.issuer,'南方银行股份有限公司','120','20','100','保证']])
        def proof(extra,prior=None):
            return loan_index([*prefix,main,*extra],'note.docx',self.issuer,'2030-09-30',assets,comparatives=prior)
        # A repeated header with the tail of a printed guarantee description introduces no second loan.
        index=proof([p(6,'续表：'),grid(7,[header,['','','','','','','所在地提供担保']])])
        self.assertTrue(index['complete_contract_inventory']['long'])
        self.assertIn('note.docx#docx/t/7/1/6',index['inventory_sources']['long'])
        for extra in [
                [grid(9,[header,['','','海外信托公司','','','','']])],
                [grid(9,[header,['','','','20.40','20.0','0.40','']])],
                [grid(9,[['贷款单位','金额'],['西江信托公司','0.40']])],
                [grid(9,[['项目','期末余额','贷款单位'],['合计','100','西江信托公司']])],
                [p(6,'本表后另列担保说明。'),grid(7,[header,['','','','','','','另一个主体担保']])],
                [p(6,'本表期末余额截至2030年6月30日。'),grid(7,[header,['1',self.issuer,'南方银行股份有限公司','120','20','100','保证']])],
                [p(6,'下表按管理层预测口径列示。'),grid(7,[header,['1',self.issuer,'南方银行股份有限公司','120','20','100','保证']])],
                [grid(9,[header+['联合出资方'],['1',self.issuer,'南方银行股份有限公司','120','20','100','保证','西江信托公司']])]]:
            with self.subTest(extra=extra):
                self.assertFalse(proof(extra)['complete_contract_inventory']['long'])
        malformed=[p(6,'期末指2030年6月31日。'),grid(7,[['项目','期末余额','年初余额'],['合计','100','40']])]
        self.assertFalse(proof(malformed)['complete_contract_inventory']['long'])
        self.assertFalse(proof(malformed,{'长期借款':(500000,['book#xlsx/balance/E41'])})['complete_contract_inventory']['long'])
        self.assertFalse(proof(malformed,{'长期借款':(400000,['other#xlsx/balance/E41'])})['complete_contract_inventory']['long'])
        self.assertTrue(proof(malformed,{'长期借款':(400000,['book#xlsx/balance/E41'])})['complete_contract_inventory']['long'])
        for heading in ('三、担保人合并财务报表项目注释','三、母公司合并财务报表项目注释'):
            with self.subTest(heading=heading):
                group=[prefix[0],p(1,heading),*prefix[2:],main]
                self.assertFalse(loan_index(group,'note.docx',self.issuer,'2030-09-30',assets)['complete_contract_inventory']['long'])

    def test_self_consistent_wrong_table_rejects_an_independently_correct_intro_date(self):
        ops,loc=self.run_case()
        intro,=[o for o in ops if o['kind']=='replace' and o['location']==loc]
        cell=next(o for o in ops if o['location'].startswith('docx/t/') and o['new']=='18.00')
        cell['new']='99.00'
        (self.root/self.paths['plan']).write_text(json.dumps({'operations':ops}),encoding='utf-8')
        base,marked,clean=[self.root/p for p in ('baseline.docx','marked.docx','clean.docx')]
        apply_protected_edits(base,marked,clean,'QA',ops)
        report=verify(self.root,clean)
        self.assertIn(intro['obligation_id'],[e.get('id') for e in report['issues']])

    def test_master_intro_requires_every_referenced_statement_to_be_current(self):
        data=[('资产负债表','短期借款','point'),('利润表','净利润','flow'),('现金流量表','经营活动产生的现金流量净额','flow')]
        periods={'point':('2030年6月末','2030年9月末'),'flow':('2030年1-6月','2030年1-9月')}
        old='发行人截至2029年末及2030年6月末的资产负债表，以及2029年度及2030年1-6月的利润表及现金流量表如下：'
        for missing in (True,False):
            with self.subTest(missing=missing):
                sheets=[('合并'+name,[['项目',*periods[kind]],[label,21,None if missing and name=='现金流量表' else 28]])
                        for name,label,kind in data]
                self.job([],sheets)
                base=self.root/'baseline.docx'
                doc=Document(base)
                p=doc.add_paragraph(old)
                for j,(name,label,kind) in enumerate(data):
                    doc.add_paragraph('表2-'+str(j+1)+' 发行人合并'+name)
                    doc.add_paragraph('单位：万元')
                    tab=doc.add_table(rows=2,cols=3)
                    history='2029年末' if kind=='point' else '2029年度'
                    for row,fields in zip(tab.rows,[['项目',periods[kind][0],history],[label,'21.00','18.00']]):
                        for cell,field in zip(row.cells,fields):cell.text=field
                doc.save(base)
                self.data['baseline_sha256']=self.data['materials'][0]['sha256']=hashlib.sha256(base.read_bytes()).hexdigest()
                (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
                info=prepare(self.root)
                ops=json.loads((self.root/info['plan']).read_bytes())['operations']
                loc=f'docx/p/{doc.element.body.index(p._p)}'
                matching=[o for o in ops if o['location']==loc and o['kind']=='replace']
                if missing:
                    self.assertEqual(matching,[])
                else:
                    self.assertEqual([o['new'] for o in matching],[old.replace('6月','9月')])
