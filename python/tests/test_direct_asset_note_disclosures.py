import hashlib
import json
import unittest
from docx import Document
from openpyxl import load_workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


class PhysicalAssetNoteDisclosures(unittest.TestCase):
    def run_job(self,fixture,base,original):
        root=fixture.root
        original.save(root/base)
        data=json.loads((root/'input.json').read_bytes())
        for material in data['materials']:
            material['sha256']=hashlib.sha256((root/material['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=next(m['sha256'] for m in data['materials'] if m['path']==base)
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(root)
        operations=json.loads((root/files['plan']).read_bytes())['operations']
        self.ops={op['location']:op for op in operations if op['kind']=='replace'}
        self.inserts=[op for op in operations if op['kind']=='insert_after']
        self.ledger=json.loads((root/files['ledger']).read_bytes())
        apply_protected_edits(root/base,root/'asset-tracked.docx',root/'asset-clean.docx','Synthetic QA',operations)
        self.clean_path=root/'asset-clean.docx'
        self.checked=verify(root,'asset-clean.docx')

    def restricted(self,mutation=None,historical_header='期末账面价值',period_conflict=False):
        from test_direct_restricted_assets import RestrictedAssets
        fixture=RestrictedAssets()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.job()
        d=Document(fixture.root/'base.docx')
        d.tables[-1].cell(0,1).text=historical_header
        d.add_paragraph('本募集说明书的财务数据均为合并口径。')
        detail=next(p for p in d.paragraphs if '发行人及下属子公司受限资产' in p.text)
        detail.text='截至2036年6月末，发行人及下属子公司受限资产账面价值为12.00万元，具体情况如下：'
        risk=d.add_paragraph('截至2036年6月末，发行人受限制资产为12.00万元，主要为抵押的存货。此外，发行人存在融资租赁物受限及收益权质押的情况。')
        if mutation:
            notes=Document(fixture.root/'notes.docx')
            mutation(notes.tables[-1])
            notes.save(fixture.root/'notes.docx')
        if period_conflict:
            notes=Document(fixture.root/'notes.docx')
            next(p for p in notes.paragraphs if '金额单位' in p.text).text+='除另有指明者外，“期末”指2036年6月31日。'
            notes.save(fixture.root/'notes.docx')
        idx=lambda p:'docx/p/'+str(list(d.element.body).index(p._p))
        title=next(p for p in d.paragraphs if '表1-2' in p.text)
        self.risk,self.detail,self.title=idx(risk),idx(detail),idx(title)
        self.table=f'docx/t/{fixture.original}'
        self.deduction=fixture.loc
        self.run_job(fixture,'base.docx',d)

    def test_rolls_each_bound_restricted_row_and_separates_historical_collateral_wording(self):
        self.restricted()
        self.assertIn('2036年9月末',self.ops[self.title]['new'])
        self.assertIn('5.00万元，具体情况如下',self.ops[self.detail]['new'])
        self.assertIn('5.00万元，按截至2036年6月末的原披露，主要为抵押的存货',self.ops[self.risk]['new'])
        self.assertIn('按截至2036年6月末的原披露，此外',self.ops[self.risk]['new'])
        self.assertEqual(self.ops[self.table+'/2/1']['new'],'2.00')
        self.assertEqual(self.ops[self.table+'/3/1']['new'],'5.00')
        self.assertTrue(self.checked['ok'],self.checked['issues'])

    def test_contradictory_note_total_cannot_roll_the_table_or_paragraph(self):
        self.restricted(lambda t:setattr(t.cell(3,1),'text','90000'))
        self.assertNotIn(self.risk,self.ops)
        self.assertNotIn(self.title,self.ops)

    def test_restricted_amount_or_balance_does_not_certify_an_asset_carrying_value(self):
        for header in ('期末受限金额','期末受限余额'):
            with self.subTest(note=header,history='期末账面价值'):
                self.restricted(lambda t:setattr(t.cell(0,1),'text',header))
                self.assertNotIn(self.title,self.ops)
                self.assertNotIn(self.table+'/2/1',self.ops)
                self.assertNotIn(self.risk,self.ops)
                self.assertNotIn(self.detail,self.ops)
        with self.subTest(note='期末受限金额',history='期末受限金额'):
            self.restricted(lambda t:setattr(t.cell(0,1),'text','期末受限金额'),historical_header='期末受限金额')
            self.assertNotIn(self.detail,self.ops)

    def test_changed_reason_keeps_the_detail_table_dated_even_with_a_proved_total(self):
        self.restricted(lambda t:setattr(t.cell(2,2),'text','司法冻结'))
        self.assertNotIn(self.title,self.ops)
        self.assertNotIn(self.table+'/2/1',self.ops)
        self.assertIn('5.00万元，按截至2036年6月末的原披露，具体情况如下',self.ops[self.detail]['new'])

    def land(self,broken=False,mix='土地使用权和软件',subject='发行人',period_conflict=False):
        from test_direct_carrying_component import CarryingComponents
        fixture=CarryingComponents()
        fixture.job(subtype=True,note_net='26000' if broken else '24000')
        self.addCleanup(fixture.doCleanups)
        def rename(t):
            return t.replace('固定资产','无形资产').replace('机器设备','土地使用权').replace('停用设备','划拨地').replace('房屋','软件').replace('折旧','摊销')
        for file in ('origin.docx','notes.docx'):
            doc=Document(fixture.root/file)
            for p in doc.paragraphs:
                p.text=rename(p.text)
            if period_conflict and file=='notes.docx':
                next(p for p in doc.paragraphs if '金额单位' in p.text).text+='除另有指明者外，“期末”指2033年6月31日。'
            for table in doc.tables:
                for row in table.rows:
                    for c in row.cells:
                        c.text=rename(c.text)
            doc.save(fixture.root/file)
        wb=load_workbook(fixture.root/'amounts.xlsx')
        for sheet in wb:
            for row in sheet:
                for c in row:
                    if isinstance(c.value,str):
                        c.value=rename(c.value)
        wb.save(fixture.root/'amounts.xlsx')
        wb.close()
        d=Document(fixture.root/'origin.docx')
        p=next(p for p in d.paragraphs if '其中划拨地' in p.text)
        p.text=p.text.replace('占总资产的2.00%','占总资产的1.00%').replace('发行人',subject)
        q=d.add_paragraph(f'截至2033年5月末，{subject}的无形资产主要由{mix}构成，其中土地使用权占全部无形资产的25.00%。')
        self.landloc=fixture.loc
        self.mixloc='docx/p/'+str(list(d.element.body).index(q._p))
        self.run_job(fixture,'origin.docx',d)

    def test_land_total_and_mix_use_carrying_value_not_unsupported_land_subclass(self):
        self.land()
        txt=self.ops[self.landloc]['new']
        self.assertIn('2033年7月末',txt)
        self.assertIn('土地使用权账面价值为2.40万元',txt)
        self.assertIn('按截至2033年5月末的原披露，其中划拨地账面价值为1.00万元，占总资产的1.00%',txt)
        self.assertIn('26.67%',self.ops[self.mixloc]['new'])
        disclosed=''.join(op['new'] for op in self.inserts if op['location']==self.landloc)
        self.assertNotIn('土地使用权待核实',disclosed)
        self.assertIn('划拨地',disclosed)
        self.assertTrue(self.checked['ok'],self.checked['issues'])
        self.land(broken=True)
        self.assertNotIn(self.landloc,self.ops)
        self.assertNotIn(self.mixloc,self.ops)

    def test_unreconciled_classes_and_other_owners_keep_their_historical_date(self):
        self.land(mix='土地使用权和特许经营权')
        self.assertIn(self.landloc,self.ops)
        self.assertNotIn(self.mixloc,self.ops)
        self.land(subject='发行人母公司')
        self.assertNotIn(self.landloc,self.ops)
        self.assertNotIn(self.mixloc,self.ops)

    def test_conflicting_land_numerator_keeps_the_old_statement_and_dates_the_printed_share(self):
        self.land(period_conflict=True)
        for loc in (self.landloc,self.mixloc):
            self.assertNotIn(loc,self.ops)
            disclosures=[op['new'] for op in self.inserts if op['location']==loc]
            text=next(v for v in disclosures if '24,000.00元' in v)
            self.assertIn('2033年6月31日',text)
            self.assertIn('待核实',text)
            self.assertIn(text,[p.get('disclosure') for p in self.checked['pending']])
        self.assertIn('26.67%',text)

    def test_reconciled_cash_total_cannot_date_restricted_assets(self):
        self.restricted(period_conflict=True)
        for loc in (self.risk,self.detail,self.title):
            self.assertNotIn(loc,self.ops)
            text=next(o['new'] for o in self.inserts if o['location']==loc and '50,000.00元' in o['new'])
            self.assertIn('2036年6月31日',text)
            self.assertIn('待核实',text)
            self.assertIn(text,[p.get('disclosure') for p in self.checked['pending']])
        self.assertIn('存货',text)
        adjusted=self.ops[self.deduction]
        basis,=[op for op in self.inserts if op['location']==self.deduction]
        self.assertEqual(basis['position'],'before')
        original_assessment,original_figures=adjusted['old'].split('。',1)
        self.assertTrue(adjusted['new'].startswith(original_assessment+'。'))
        self.assertIn(original_figures,basis['new'])
        for condition in ('同日同口径','该日期不存在','待核实'):
            self.assertIn(condition,basis['new'])
        paragraphs=[p.text for p in Document(self.clean_path).paragraphs]
        self.assertEqual(paragraphs.count(basis['new']),1)
        self.assertEqual(paragraphs.count(adjusted['new']),1)
        self.assertEqual(paragraphs.index(basis['new'])+1,paragraphs.index(adjusted['new']))
        summary,=[p['disclosure'] for p in self.checked['pending'] if p['id']==adjusted['obligation_id']]
        for figure in ('60.00万元','3.00万元','15.00万元','42.00万元'):
            self.assertIn(figure,adjusted['new'])
            self.assertIn(figure,summary)
        self.assertIn('60.00万元',summary.split('。')[0])
        self.assertNotIn('受限货币资金',summary.split('。')[0])
        self.assertIn('若该受限金额与主表同日同口径',summary)
        self.assertIn('待核实',summary)
        self.assertTrue(self.checked['ok'],self.checked['issues'])
