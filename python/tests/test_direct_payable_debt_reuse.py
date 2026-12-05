import unittest
import hashlib
from docx import Document
from bondbuddy_file_authoring import direct_obligations as ob, direct_debt_component_periods as debt
from bondbuddy_file_authoring import direct_payable_components as payable
from bondbuddy_file_authoring.direct_obligations_narrative import numeric
from bondbuddy_file_authoring.direct_note_period_limits import independent_source,source_columns
import test_direct_component_share as fixtures
import test_direct_payable_components as ordinary


class PayableDebtReuse(unittest.TestCase):
    setUp=fixtures.ComponentShare.setUp
    job=ordinary.PayableComponents.job

    def check_ordinary_policy(self,line,where,permitted):
        day='2036-09-30'
        self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
        data=ob.load(self.root/'input.json');path=self.root/'notes.docx';doc=Document(path)
        if where=='chapter':
            doc.paragraphs[2].insert_paragraph_before(line)
        else:
            doc.add_paragraph(line)
        doc.save(path)
        next(m for m in data['materials'] if m['path']=='notes.docx')['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        builder,*_=ob.classify_locked_inputs(self.root,data)
        sources=builder.facts.component_shares
        fields=source_columns(sources,day)
        offset=int(where=='chapter')
        net=f'notes.docx#docx/t/{self.summary+offset}/1/1'
        members=[(fields[ref].value,ref) for ref in (f'notes.docx#docx/t/{t+offset}/1/1' for t in (self.detail,self.last))]
        field=fields[net]
        index={'line_items':{('长期应付款','长期应付款'):[(field.value,net)]},'bonds':[],'lease_members':members}
        totals={'lease_net':(field.value,[net]),'lease':(field.value+100,[net])}
        debt.bind_operands(builder,index,totals,day)
        narrative=payable.prove(sources,self.old,self.loc)
        dated_text=bool(narrative and '2036年9月30日，发行人合并报表附注中长期应付款分项' in narrative['text'])
        self.assertEqual((bool(independent_source(builder.facts,field,day)),dated_text,
                          bool(totals.get('dated_noncurrent_lease')),not debt.fields(totals,'lease_net')),
                         (permitted,)*4)
        self.assertEqual(numeric(sources.principal('长期应付款',day)),330000)

    def test_chapter_restriction_governs_ordinary_balance_prose_and_lease_reuse(self):
        for line in ('本章长期应付款分类表不得用于认定分类或明细的报告期归属。','本章长期应付款分类表按公允价值列示。',
                     '本章以下分类只包含部分项目。','本章分类表截至2036年9月29日。'):
            with self.subTest(line=line):
                self.check_ordinary_policy(line,'chapter',False)

    def test_another_accounts_chapter_restriction_leaves_the_payable_witness_in_force(self):
        self.check_ordinary_policy('本章存货分类表按母公司口径列示。','chapter',True)

    def test_comparative_classification_and_ordinary_detail_use_the_actual_historical_basis(self):
        for table in (1,2):
            for line,permitted in [('注：本表不得用于认定报告期归属。',False),('注：本表为评估价值，不代表账面余额。',False),
                                   ('注：本表不使用公允价值，一律按账面余额列示。',True)]:
                with self.subTest(table=table,line=line):
                    day='2036-09-30';self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
                    data=ob.load(self.root/'input.json');path=self.root/'base.docx';doc=Document(path)
                    paragraph=doc.add_paragraph(line);doc.tables[table]._tbl.addnext(paragraph._p)
                    doc.save(path)
                    data['baseline_sha256']=data['materials'][0]['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
                    builder,*_=ob.classify_locked_inputs(self.root,data)
                    fields=source_columns(builder.facts.component_shares,day)
                    value=fields[f'notes.docx#docx/t/{self.summary}/1/1']
                    self.assertEqual(bool(independent_source(builder.facts,value,day)),permitted)

    def test_a_qualification_attached_to_the_last_continuation_governs_its_total(self):
        for line in ('注：本表不得用于认定报告期归属。','注：本表为评估价值，不代表账面余额。',
                     '注：本表仅列示部分融资租赁项目。'):
            with self.subTest(line=line):
                self.check_ordinary_policy(line,'after',False)

    def test_a_verified_ordinary_subaccount_dates_only_the_matching_full_noncurrent_lease_operand(self):
        day='2036-09-30';self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
        builder,*_=ob.classify_locked_inputs(self.root,ob.load(self.root/'input.json'))
        fields=source_columns(builder.facts.component_shares,day)
        net=f'notes.docx#docx/t/{self.summary}/1/1'
        refs=[f'notes.docx#docx/t/{t}/1/1' for t in (self.detail,self.last)]
        members=[(fields[ref].value,ref) for ref in refs]
        self.assertTrue(independent_source(builder.facts,fields[net],day))
        for claimed,verified in [(members,True),(members[:1],False),(members*2,False),
                                 ([(members[0][0]+1,members[0][1]),members[1]],False)]:
            with self.subTest(claimed=claimed):
                amount=fields[net].value
                index={'line_items':{('长期应付款','长期应付款'):[(amount,net)]},'bonds':[],'lease_members':claimed}
                totals={'lease_net':(amount,[net]),'lease':(amount+100,[net])}
                debt.bind_operands(builder,index,totals,day)
                self.assertEqual(not debt.fields(totals,'lease_net'),verified)
                if verified:
                    self.assertTrue(set(refs)<=set(totals['lease_net'][1]))
                    self.assertTrue(any('#xlsx/' in p for p in totals['lease_net'][1]))

    def test_an_ordinary_nonlease_payable_is_not_relabelled_as_lease_debt(self):
        day='2036-09-30';self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
        data=ob.load(self.root/'input.json');path=self.root/'notes.docx';doc=Document(path)
        doc.tables[1].cell(1,0).text='甲方有限公司设备应付款'
        doc.save(path)
        next(m for m in data['materials'] if m['path']=='notes.docx')['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        builder,*_=ob.classify_locked_inputs(self.root,data)
        fields=source_columns(builder.facts.component_shares,day)
        net=f'notes.docx#docx/t/{self.summary}/1/1'
        self.assertTrue(independent_source(builder.facts,fields[net],day))
        members=[(fields[ref].value,ref) for ref in (f'notes.docx#docx/t/{t}/1/1' for t in (self.detail,self.last))]
        index={'line_items':{('长期应付款','长期应付款'):[(fields[net].value,net)]},'bonds':[],'lease_members':members}
        totals={'lease_net':(fields[net].value,[net])}
        debt.bind_operands(builder,index,totals,day)
        self.assertTrue(debt.fields(totals,'lease_net'))
