import copy
import json
import unittest
from decimal import Decimal
from types import SimpleNamespace

class SegmentDisclosureRecords(unittest.TestCase):
    def test_normal_bind_merges_verified_repeated_totals_and_keeps_each_physical_reference(self):
        from test_direct_income_schedules import IncomeSchedules
        from bondbuddy_file_authoring.direct_obligations import classify_locked_inputs

        fixture=IncomeSchedules()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.build()
        builder,*_=classify_locked_inputs(fixture.root,json.loads((fixture.root/'input.json').read_bytes()))
        sources=builder.facts.component_shares
        self.assertTrue(getattr(sources,'segment_disclosure_records',[]),'Verified rows were missing from the narrative evidence inventory.')
        from bondbuddy_file_authoring import direct_segment_disclosure_records as disclosures
        records=sources.segment_disclosure_records
        claim=dict(alias='营业收入',scope='consolidated',kind='flow',before='2031-06-30',end='2031-09-30',
                   dated_printed=[('2029-12-31','120','万元'),('2030-12-31','100','万元'),('2031-06-30','50','万元')])
        selected=disclosures.matches(records,**claim)
        self.assertEqual(selected['current']['value'],Decimal(80))
        for table in fixture.tables:
            self.assertIn(f'base.docx#docx/t/{table}/2/1',selected['history']['2031-06-30']['refs'])
        self.assertFalse(any('零售收入' in r['aliases'] for r in records))
        for change in ('current','history','source_identity'):
            other=copy.deepcopy(selected)
            if change=='current':
                other['current']['value']+=1
            elif change=='history':
                other['history']['2029-12-31']['value']+=1
            else:
                other['source_identity']=('different input',)
            self.assertIsNone(disclosures.matches([selected,other],**claim))

    def test_parent_identity_complete_history_zeros_and_percent_units(self):
        from bondbuddy_file_authoring import direct_segment_disclosure_records as disclosures
        source=SimpleNamespace(issuer='合成示例集团有限公司',base='base.docx',
                 data=dict(baseline_sha256='a'*64,materials=[dict(path='base.docx',sha256='a'*64),
                          dict(path='note.docx',sha256='b'*64),dict(path='book.xlsx',sha256='c'*64)]),
                 cell=lambda t,r,c:f'base.docx#docx/t/{t["index"]}/{r}/{c}')
        periods=['2038-06-30','2037-12-31','2036-12-31']
        block=dict(index=4,rows=[['项目','2038年1-6月','','2037年度','','2036年度',''],
                   ['项目','毛利润','毛利率','毛利润','毛利率','毛利润','毛利率'],
                   ['甲业务','18','20','20','30','10','20'],['其中：零售业务','16','12','12','10','20','8'],
                   ['乙业务','10','10','10','10','10','10'],['其中：零售业务','8','9','6','8','4','7'],
                   ['空格业务','0','0','','0','0','0'],['合计','28','20','30','21','20','17']])
        plan=(0,2,{p:{'amount':2*i+1,'margin':2*i+2} for i,p in enumerate(periods)})
        witness=('consolidated',periods[0],'2038-09-30',Decimal(60000),Decimal(20),{'book.xlsx#xlsx/sheet/B2'})
        members=[((Decimal(40000),Decimal(20000),1,1),None),((Decimal(30000),Decimal(24000),1,1),0),
                 ((Decimal(50000),Decimal(40000),1,1),None),((Decimal(30000),Decimal(25000),1,1),2),
                 ((Decimal(50000),Decimal(50000),1,1),None)]
        disclosures.register(source,block,'营业毛利润及毛利率','万元',plan,witness,members,{'note.docx#docx/t/8/2/1'})
        claim=dict(alias='零售毛利率',scope='consolidated',kind='flow',before=periods[0],end='2038-09-30',
                   dated_printed=list(zip(periods,['12','10','8'],['%']*3)))
        def find(**overrides):
            return disclosures.matches(source.segment_disclosure_records,**{**claim,**overrides})
        self.assertIsNone(find())
        self.assertEqual(find(parent='甲业务')['current']['value'],Decimal(20))
        self.assertIsNone(find(parent='乙业务'))
        self.assertIsNone(find(parent='甲业务',dated_printed=claim['dated_printed'][:-1]))
        self.assertIsNone(find(parent='甲业务',dated_printed=[claim['dated_printed'][0]]*3))
        self.assertIsNone(find(parent='甲业务',dated_printed=list(zip(periods,['12','10','8'],['元']*3))))
        self.assertIsNone(find(parent='甲业务',scope='parent'))
        self.assertIsNone(find(parent='甲业务',end='2038-12-31'))
        self.assertIsNone(find(alias='空格业务毛利润',dated_printed=list(zip(periods,['0']*3,['万元']*3))))
        self.assertEqual(find(alias='空格业务毛利率',dated_printed=list(zip(periods,['0']*3,['%']*3)))['current']['value'],0)
