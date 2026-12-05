import unittest
from types import SimpleNamespace
from zipfile import ZipFile

from docx import Document
from bondbuddy_file_authoring import direct_note_period_limits as limits
from bondbuddy_file_authoring.direct_obligations import verify
from bondbuddy_file_authoring.word_patch import q, xml
from test_direct_asset_note_columns import block
import test_direct_balance_change_disclosures as fixture


class BalanceMovementCalendar(unittest.TestCase):
    def test_scoped_flow_dates_follow_the_physical_statement_account(self):
        day = '2034-09-30'
        owner = fixture.ISSUER
        balance = '资产负债表项目“期末”指2034年6月31日。'
        profit = '利润表以及现金流量表项目“上期”指2033年1-6月，“本期”指2034年1-6月。'
        own = '资产负债表项目“本期”指2034年1-3月。'
        roll = [['项目','年初余额','本期增加','本期减少','期末余额'],['合成项目甲','50','3','12','41']]
        flow = [['项目','本期金额','上期金额'],['合成项目甲','12','4']]
        topics = {'递延收益':'balance','长期应付款':'balance','其他收益':'income','收到其他与经营活动有关的现金':'cashflow'}
        for statements in (balance+profit, balance+own+profit, balance+profit+own):
            with self.subTest(statements=statements):
                notes = [dict(index=0,text=owner+'2034年1-9月财务报表附注'),
                         dict(index=1,text='三、合并财务报表项目附注'),dict(index=2,text=statements+'金额单位为元。')]
                for position,(label,kind) in enumerate(topics.items()):
                    i=3+position*2
                    notes.extend([dict(index=i,text='（'+'一二三四'[position]+'）'+label),
                                  block(i+1,roll if kind=='balance' else flow)])
                by_key={label:[dict(topic=kind, source='b.xlsx#xlsx/sheet/D7',issuer_statement_evidence=['b.xlsx#xlsx/sheet/A1'])]
                        for label,kind in topics.items()}
                index=SimpleNamespace(by_key=by_key,bound=lambda *args:True)
                sources=SimpleNamespace(issuer=owner,notes=[('n.docx',notes)],series=SimpleNamespace(index=index))
                fields=limits.source_columns(sources,day)
                for t in (4,6):
                    self.assertIn('6月31日',fields[f'n.docx#docx/t/{t}/1/4'].definition)
                    for c in (2,3):
                        ref=f'n.docx#docx/t/{t}/1/{c}'
                        if own in statements:
                            self.assertEqual(limits.column_definition(fields[ref]),'资产负债表项目“本期”指“2034年1-3月”')
                        else:
                            self.assertNotIn(ref,fields)
                for t in (8,10):
                    text=limits.column_definition(fields[f'n.docx#docx/t/{t}/1/1'])
                    self.assertIn('利润表以及现金流量表项目',text)
                    self.assertIn('2034年1-6月',text)
                    self.assertIn('2033年1-6月',text)

    def test_named_rollforward_keeps_its_endpoint_in_both_word_views_and_summary(self):
        schedule=[['项目','年初余额','本期增加','本期减少','期末余额'],
                  ['设备维护','8000','','5000','3000'],['车间维修','2000','','1000','1000'],
                  ['合计','10000','','6000','4000']]
        definition='2034年6月31日数据。利润表以及现金流量表项目“上期”指2033年1-6月，“本期”指2034年1-6月'
        root,items,ops=fixture.BalanceChangeDisclosures.job(self,current=4000,composition=schedule,definition=definition)
        item,=items
        op,=ops
        self.assertFalse(item['composition_supported'])
        self.assertIn('设备维护减少5,000.00元',op['new'])
        self.assertIn('资产负债表项目“期末”指“2034年6月31日数据”',op['new'])
        self.assertNotIn('利润表',op['new'])
        self.assertIn('仍待核实',op['new'])
        self.assertIn(op['new'],[p.text for p in Document(root/'clean.docx').paragraphs])
        with ZipFile(root/'marked.docx') as document:
            paras=xml(document.read('word/document.xml')).iter(q('p'))
            self.assertTrue(any(''.join(n.text or '' for n in p.iter(q('t')))==op['new'] for p in paras))
        pending=verify(root,root/'clean.docx')['pending']
        self.assertEqual(next(p['disclosure'] for p in pending if p['id']==item['id']),op['new'])
