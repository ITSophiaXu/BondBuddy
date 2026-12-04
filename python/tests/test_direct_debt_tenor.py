import tempfile,unittest
from pathlib import Path
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch
from bondbuddy_file_authoring import direct_debt_tenor as m


class TenorEvidence(unittest.TestCase):
    def test_denominator_period_and_partial_subclasses_have_physical_dispositions(self):
        rows=[['项目','2034年4月末',''],['','金额','占比'],['银行贷款','12.00','60.00'],['华北某类','9.00','45.00'],['合计','20.00','100.00']]
        prior={'银行贷款':D(120000),'合计':D(200000)}
        now={'银行贷款':D(200000),'合计':D(500000)}
        data=m.projection(rows,(prior,now),'万元',(1,2),'2034-04-30')
        self.assertEqual(data[2,1],('12.00','20.00',None))
        self.assertEqual(data[2,2],('60.00','40.00',None))
        self.assertEqual(data[3,1],('9.00','本期未核实（原2034-04-30列示9.00）','2034-04-30'))
        self.assertEqual(data[4,2],('100.00','100.00',None))
        rows[2][2]='50.00'
        with self.assertRaises(m.AmbiguousNote):m.projection(rows,(prior,now),'万元',(1,2),'2034-04-30')
        rows[2][2]='60.00';rows[3][0]='银行贷款'
        with self.assertRaises(m.AmbiguousNote):m.projection(rows,(prior,now),'万元',(1,2),'2034-04-30')

    def test_flat_loan_identity_descriptors_do_not_mask_numeric_scope_declarations(self):
        t={'rows':[['序号','借款单位','一年内到期非流动负债（万元）','期末净额（万元）','借款期限'],['','工程有限公司','','','2037.11.26']]}
        self.assertEqual(len(m.loan_headers(t)),1)
        t={'rows':[['序号','借款单位','贷款单位','担保方式','借款余额（万元）'],['','借方','','','1.00']]}
        self.assertTrue(m.schedule.header_basis_safe(m.loan_headers(t),'测试股份有限公司','consolidated'))
        t['rows'][0][4]+='（母公司口径）'
        self.assertFalse(m.schedule.header_basis_safe(m.loan_headers(t),'测试股份有限公司','consolidated'))

    def test_only_a_whole_issuer_subset_claim_reconciled_to_history_can_receive_a_broader_supplement(self):
        from bondbuddy_file_authoring.direct_obligations import Builder
        issuer='合成机构有限公司';base='old.docx'
        sources=SimpleNamespace(base=base,issuer=issuer,notes=[])
        builder=Builder({'baseline_path':base},SimpleNamespace(issuer=issuer,component_shares=sources),[],{}, {})
        hist={'lease':D('1000000')}
        amounts={'lease':(D('2000000'),['notes.docx#docx/t/9/2/1'])}
        before,end='2034-04-30','2034-09-30'
        old='截至2034年4月末，发行人设备融资租赁余额为100.00万元，具体情况如下：'
        block={'text':old,'index':2}
        self.assertTrue(m.preserve_lease_subset(builder,block,amounts,hist,before,end))
        self.assertEqual(len(builder.operations),1)
        operation=builder.operations[0]
        self.assertEqual((operation['kind'],operation['old']),('insert_after',old))
        self.assertIn('设备融资租赁余额待核实',operation['new'])
        self.assertIn('合并口径融资租赁余额（含一年内到期部分）为200.00万元',operation['new'])
        for text in (old.replace('发行人','担保人'),old.replace('2034','2033'),old.replace('设备',''),
                     old+'另有其他披露。'):
            self.assertFalse(m.preserve_lease_subset(builder,dict(block,text=text),amounts,hist,before,end))
        self.assertTrue(m.preserve_lease_subset(builder,dict(block,text=old.replace('100.00','100.10')),amounts,hist,before,end))
        mixed=old+'截至2034年4月末，发行人有息负债余额为100.00万元。'
        self.assertTrue(m.preserve_lease_subset(builder,dict(block,text=mixed),amounts,hist,before,end))
        self.assertEqual(len(builder.operations),1)

    def test_maturity_sentence_needs_same_subject_and_period(self):
        issuer='合成长河有限公司'
        candidates=[('截至报告期末，公司于',True),('截至2034年4月末，发行人于',True),
                    ('截至2033年4月末，发行人于',False),('截至报告期末，担保人于',False),
                    ('预测截至报告期末，公司于',False),('截至报告期末，某设备公司于',False),('发行人于',False)]
        for prefix,expected in candidates:
            title=prefix+'一年以内到期的债务为5亿元。'
            self.assertEqual(m.current_issuer_maturity(dict(text=title),len(prefix),'2034-04-30',issuer),expected,prefix)
            self.assertFalse(m.current_issuer_maturity(dict(text=title,entity_section={'name':'其他公司'}),len(prefix),'2034-04-30',issuer))

    def test_existing_target_preserves_comparison_columns_and_discloses_conflicts_in_real_word(self):
        from docx import Document
        from bondbuddy_file_authoring.direct_source_facts import word_content
        from bondbuddy_file_authoring.direct_obligations import Builder,FinalLocations
        from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
        from bondbuddy_file_authoring.direct_source_facts import periods
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'base.docx';doc=Document()
            doc.add_paragraph('表8-2 截至2034年9月末发行人合并有息负债期限结构')
            doc.add_paragraph('单位：万元')
            tab=doc.add_table(rows=0,cols=7)
            for row in [
                ('项目','一年以内（含1年）','','2034年9月末','','2034年4月末',''),
                ('','金额','占比','金额','占比','金额','占比'),
                ('银行贷款','9.00','60.00','60.07','60.00','12.00','60.00'),
                ('未知银行分类','3.00','20.00','2.00','2.00','9.00','45.00'),
                ('合计','15.00','100.00','100.00','100.00','20.00','100.00')]:
                for c,t in zip(tab.add_row().cells,row):c.text=t
            for c in (1,3,5):tab.cell(0,c).merge(tab.cell(0,c+1))
            doc.save(source)
            blocks={b['index']:b for b in word_content(source)}
            t=blocks[2]
            issuer='测试股份有限公司';before='2034-04-30';end='2034-09-30'
            f=SimpleNamespace(base='base.docx',issuer=issuer,blocks=blocks,scope_refs=[],para=lambda i:f'base.docx#docx/p/{i}')
            past={'银行贷款':D(120000),'合计':D(200000)}
            new={'银行贷款':D(600000),'合计':D(1000000)}
            due={'银行贷款':D(90000),'合计':D(150000)}
            for valid in [True,False]:
                with self.subTest(valid=valid):
                    b=Builder({'baseline_path':'base.docx'},SimpleNamespace(issuer=issuer,component_shares=f),[],{}, {})
                    b.add('ready','period_header','docx/t/2/0/3','2034年4月末','reporting_column',new='2034年9月末')
                    ctx=patch.object(m,'values',return_value=((past,new),(past,due))) if valid else patch.object(m,'values',side_effect=m.AmbiguousNote)
                    with ctx:m.bind_tenor(b,(t,'tenor','万元',{},[]),[],{}, {},{},before,end)
                    outputs=[root/(str(valid)+s+'.docx') for s in ('tracked','clean')]
                    apply_protected_edits(source,*outputs,'QA',b.operations)
                    self.assertEqual(verify_protected_edits(source,*outputs,'QA',b.operations)['status'],'passed')
                    loc=FinalLocations(outputs[1],b.operations)
                    self.assertEqual(loc.read('docx/t/2/0/3'),t['rows'][0][5])
                    self.assertEqual(loc.read('docx/t/2/2/5'),'12.00')
                    self.assertEqual(loc.read('docx/t/2/2/3'),'本期未核实（原2034-09-30列示60.07）')
                    self.assertEqual(loc.read('docx/t/2/2/1'),'9.00' if valid else '本期未核实（原2034-09-30列示9.00）')
                    if valid:self.assertEqual(loc.read('docx/t/2/2/4'),'60.00')
                    self.assertEqual(m.schedule.existing_period_gap(loc.read('docx/t/2/3/3'),end),loc.read('docx/t/2/3/3'))
                    self.assertEqual([x[0] for x in periods(loc.read('docx/p/0'))],[end])
