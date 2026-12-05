import hashlib
import json
import unittest
from docx import Document
from openpyxl import load_workbook
import test_direct_income_schedules as fixture
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits

PARENT='营业外收入'
MEMBER='与日常活动无关的政府补助'
ORIGINAL='报告期内，发行人营业外收入分别为5.00万元、4.00万元及3.00万元。其中，与日常活动无关的政府补助分别为2.00万元、1.00万元及1.00万元。'


class NoteFlowNarrative(unittest.TestCase):
    def run_case(self,*,original=ORIGINAL,current=2,parent_current=6,comparative=5,note_name=MEMBER,unit='万元',
                 fixed=None,issuer_scope=None,heading=None,note_period='2031年1-9月'):
        f=fixture.IncomeSchedules()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.build(note_period=note_period)
        root=f.root
        base=Document(root/'base.docx')
        for p in base.paragraphs:
            if '财务费用明细' in p.text:p.text=p.text.replace('财务费用明细',PARENT+'明细')
        main,table=base.tables[0],base.tables[-1]
        main.cell(3,0).text=PARENT
        table.cell(1,0).text=MEMBER
        if fixed:table.cell(1,2).text=fixed
        if issuer_scope:table.cell(0,2).text+=issuer_scope
        if heading:base.add_paragraph(heading)
        paragraph=base.add_paragraph(original)
        loc='docx/p/'+str(list(base.element.body).index(paragraph._p))
        base.save(root/'base.docx')
        note=Document(root/'note.docx')
        for p in note.paragraphs:
            if '财务费用' in p.text:p.text=p.text.replace('财务费用',PARENT)
            if '金额单位' in p.text:p.text=p.text.replace('万元',unit)
        note.tables[0].cell(1,0).text=note_name
        note.tables[0].cell(1,1).text=str(current)
        note.tables[0].cell(2,1).text=str(parent_current-current)
        note.tables[0].cell(3,1).text=str(parent_current)
        note.tables[0].cell(3,2).text=str(comparative)
        note.save(root/'note.docx')
        book=load_workbook(root/'quarter.xlsx')
        book.active.cell(6,1).value=PARENT
        book.active.cell(6,2).value=parent_current
        book.save(root/'quarter.xlsx')
        book.close()
        manifest=root/'input.json'
        data=json.loads(manifest.read_bytes())
        for m in data['materials']:
            m['sha256']=hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        manifest.write_text(json.dumps(data),encoding='utf8')
        paths=prepare(root)
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        items=json.loads((root/paths['ledger']).read_bytes())['obligations']
        marked,clean=root/'marked.docx',root/'clean.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        result=verify(root,'clean.docx')
        if unit=='元':
            # The signed note now differs from the primary statement by 10,000x. Its original open review must survive.
            self.assertEqual([(i['location'],i['kind'],i['code']) for i in result['issues']],
                             [(loc,'narrative','disclosure_unverified')])
        else:
            self.assertTrue(result['ok'],result['issues'])
        self.root,self.paths=root,paths
        return [p.text for p in Document(clean).paragraphs],[v for v in items if v['location']==loc]

    def test_conflicting_member_calendar_limits_only_the_member_in_prose_and_table(self):
        body,items=self.run_case(note_period='2031年1-6月')
        main=next(s for s in body if s.startswith('报告期内，发行人营业外收入分别'))
        self.assertIn('及6.00万元',main)
        self.assertRegex(main,r'原报告期[^。]{0,40}与日常活动无关的政府补助分别为2.00万元、1.00万元及1.00万元')
        self.assertIn('2031年6月30日',main)
        self.assertFalse(any(o.get('note_flow_fields') for o in items))
        table=Document(self.root/'clean.docx').tables[-1]
        self.assertIn('未核实',table.cell(1,1).text)
        self.assertEqual(table.cell(3,1).text,'6.00')
        # A forged plan, ledger and Word cell must not be able to remove the source's calendar.
        bad=Document(self.root/'clean.docx')
        bad.tables[-1].cell(1,1).text='2.00'
        bad.save(self.root/'changed.docx')
        original=Document(self.root/'base.docx')
        original_index=list(original.element.body).index(original.tables[-1]._tbl)
        loc=f'docx/t/{original_index}/1/1'
        for key,collection,field in [('plan','operations','new'),('ledger','obligations','expected')]:
            path=self.root/self.paths[key]
            document=json.loads(path.read_bytes())
            entry=next(o for o in document[collection] if o['location']==loc and o.get(field,'').startswith('附注列示'))
            entry[field]='2.00'
            path.write_text(json.dumps(document),encoding='utf8')
        self.assertFalse(verify(self.root,'changed.docx')['ok'])

    def test_composition_of_a_rolled_primary_amount_keeps_the_historical_basis(self):
        body=ORIGINAL.split('。')[0]+'，主要为与日常活动无关的政府补助。2030年度，该项政府补助已有明确说明。'
        fixed,_=self.run_case(original=body,note_period='2031年1-6月')
        selected=next(s for s in fixed if s.startswith('报告期内，发行人营业外收入分别'))
        self.assertIn('及6.00万元',selected)
        self.assertRegex(selected,r'原报告期披露，主要为与日常活动无关的政府补助')
        self.assertTrue(selected.endswith('2030年度，该项政府补助已有明确说明。'))
        aligned,_=self.run_case(original=body)
        self.assertIn(body.replace('及3.00万元','及6.00万元'),aligned)

    def test_equal_or_changed_published_amount_has_current_comparator_and_all_original_years(self):
        for value in (1,2):
            with self.subTest(value=value):
                paragraphs,items=self.run_case(current=value)
                expected=ORIGINAL.replace('及3.00万元','及6.00万元').replace('及1.00万元',f'及{value}.00万元')
                self.assertIn(expected,paragraphs)
                fields=[f for o in items for f in o.get('note_flow_fields',[])]
                self.assertEqual([(f['parent'],f['label'],f['period']) for f in fields],[(PARENT,MEMBER,'2031-09-30')])
                signed=Document(self.root/'note.docx')
                index=list(signed.element.body).index(signed.tables[0]._tbl)
                self.assertEqual(fields[0].get('amount_refs'),[f'note.docx#docx/t/{index}/1/1'])
                self.assertFalse(any(g['label']==MEMBER for v in items for g in v.get('documentary_gaps',[])))
                evidence=[r for v in items if v.get('note_flow_fields') for r in v['evidence']]
                self.assertTrue(any(r.startswith('note.docx#docx/t/') for r in evidence))
                self.assertTrue(any('quarter.xlsx#xlsx/' in r and r.endswith('/C6') for r in evidence))

    def test_name_issuer_period_history_and_display_unit_cannot_be_substituted(self):
        for kwargs in [dict(note_name='与日常活动有关的政府补助'),dict(comparative=6),dict(unit='元'),
                       dict(fixed='8.00'),dict(issuer_scope='（担保人预测）'),
                       dict(original=ORIGINAL.replace('发行人','担保人')),dict(original=ORIGINAL.replace('万元及1.00万元','元及1.00万元')),
                       dict(original=ORIGINAL.replace(PARENT,'其他收益')),dict(original=ORIGINAL.replace(MEMBER,'地方政府补贴'))]:
            with self.subTest(kwargs=kwargs):
                paragraphs,items=self.run_case(**kwargs)
                self.assertFalse(any(v.get('note_flow_fields') for v in items))
                self.assertFalse(any(f'{MEMBER}分别为2.00万元、1.00万元及2.00万元' in p for p in paragraphs))

    def test_equal_entire_paragraph_records_a_verified_period_and_rejects_changed_receipt(self):
        paragraphs,items=self.run_case(current=1,parent_current=3)
        self.assertIn(ORIGINAL,paragraphs)
        confirmation,=[v for v in items if v['reason']=='current_note_flow_at_printed_value']
        self.assertEqual(confirmation['status'],'unchanged')
        self.assertEqual(confirmation['note_flow_fields'][0]['value'],'1.00')
        log=self.root/self.paths['ledger']
        ledger=json.loads(log.read_bytes())
        item=next(v for v in ledger['obligations'] if v['id']==confirmation['id'])
        item['note_flow_fields'][0]['parent']='其他收益'
        log.write_text(json.dumps(ledger),encoding='utf8')
        self.assertFalse(verify(self.root,'clean.docx')['ok'])
