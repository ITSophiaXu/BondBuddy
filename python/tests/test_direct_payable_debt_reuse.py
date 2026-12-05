import unittest
import hashlib
from docx import Document
from bondbuddy_file_authoring import direct_obligations as ob, direct_debt_component_periods as debt
from bondbuddy_file_authoring.direct_note_period_limits import independent_source,source_columns
import test_direct_component_share as fixtures
import test_direct_payable_components as ordinary


class PayableDebtReuse(unittest.TestCase):
    setUp=fixtures.ComponentShare.setUp
    job=ordinary.PayableComponents.job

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
