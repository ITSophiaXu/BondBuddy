"""Tests first: raw registration survives semantic column/period rejection.

Origin: a column-region migration removed earlier original coordinates and raw
source cells, including numeric/blank/dash/unparsed observations. Raw Office
registration must not depend on active periods or become financial authority.
"""
import copy
from collections import Counter
from decimal import Decimal
import unittest
from docx import Document
from .fixtures import generate,TRANSFORMS
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import serialized,q,paragraph_text


def expected_body(doc,name,role):
    out=[]
    for block,node in enumerate(doc._element.body):
        if node.tag==q('p'):
            out.append((role,name,f'docx/p/{block}',paragraph_text(node)))
        elif node.tag==q('tbl'):
            for ri,row in enumerate(node.findall(q('tr'))):
                for ci,cell in enumerate(row.findall(q('tc'))):
                    out.append((role,name,f'docx/t/{block}/{ri}/{ci}','\n'.join(paragraph_text(p) for p in cell.findall(q('p')))))
    return out


def planned(x):
    data=copy.deepcopy(x.data)
    layouts=[{'file':'original.docx','financial':False,'blocks':f.layout_document(x.original._element.body)},
             {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}]
    return f.build_plan(data,layouts)


def rows_document(owner,periods,rows,title='发行人合并资产负债表 单位：万元'):
    doc=Document();doc.add_paragraph(owner);doc.add_paragraph('第五节 财务信息');doc.add_paragraph(title)
    table=doc.add_table(rows=0,cols=len(rows[0]))
    for values in rows:
        for cell,text in zip(table.add_row().cells,values):cell.text=text
    return doc


class RawObservationInventoryTests(unittest.TestCase):
    def inventory(self,plan):
        value=plan.get('raw_observations')
        self.assertIsInstance(value,dict,'Raw original/source registration must precede semantic rejection')
        self.assertEqual(value.get('version'),'raw-office-observations-v1')
        self.assertEqual(value.get('authority'),'registration_only')
        self.assertEqual(value.get('semantic_status'),'uninterpreted')
        self.assertEqual(value.get('scope'),'provided_body_and_auxiliary_layouts')
        entries=value.get('entries',[]);self.assertTrue(entries)
        self.assertTrue(all(not any(k in r for k in ('identity','key','expected','approved')) for r in entries))
        return value

    def test_fixture_has_real_inactive_original_cells_before_registration(self):
        x=generate(case='correct');owner=x.data['target']['issuer_name'];current=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(current[:4]);dates=[f'{year-offset}年末' for offset in (1,2,3)]
        x.original=rows_document(owner,dates,[['项目',*dates],['货币资金','17.25','23.75','31.50']])
        table=next(z for z in f.layout_document(x.original._element.body) if z['kind']=='t');fields=f.fields(table,default_scope='consolidated',default_unit='万元')
        self.assertEqual(len(fields),3)
        plan=planned(x);registered={(p['old']['row'],p['old']['cell']) for p in plan['positions'] if p['kind']=='cell' and p.get('old')}
        self.assertLess(len(registered),3)
        self.assertEqual([x.original.tables[0].cell(1,c).text for c in (1,2,3)],['17.25','23.75','31.50'])

    def test_all_four_outcomes_and_transformations_keep_exact_raw_office_locations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x=generate(transform=transform,case=case);before=serialized(x.original._element);source=serialized(x.source._element)
                    ledger=self.inventory(planned(x));expected=expected_body(x.original,'original.docx','baseline')+expected_body(x.source,'notes.docx','source')
                    got=[(r['role'],r['file'],r['location'],r['text']) for r in ledger['entries']]
                    self.assertEqual(Counter(got),Counter(expected));self.assertEqual(len(got),len({(r[0],r[1],r[2]) for r in got}))
                    self.assertEqual(serialized(x.original._element),before);self.assertEqual(serialized(x.source._element),source)

    def test_old_period_cells_and_unbound_prose_do_not_disappear_with_semantic_inventory(self):
        x=generate(case='correct');owner=x.data['target']['issuer_name'];pe=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(pe[:4]);dates=[f'{year-offset}年末' for offset in (1,2,3)]
        x.original=rows_document(owner,dates,[['项目',*dates],['合成尚未归类项目','17.25','23.75','31.50']])
        x.original.add_paragraph(f'截至{dates[-1]}，合成尚未归类项目为31.50万元。')
        plan=planned(x);ledger=self.inventory(plan);rows={(r['location'],r['text']) for r in ledger['entries'] if r['role']=='baseline'}
        self.assertTrue(set((f'docx/t/3/1/{c}',text) for c,text in enumerate(('17.25','23.75','31.50'),1))<=rows)
        self.assertIn(('docx/p/4',x.original.paragraphs[-1].text),rows)
        self.assertEqual(ledger.get('missing_inputs',[]),[])

    def test_unknown_source_columns_keep_zero_blank_dash_and_unparsed_as_raw_pending(self):
        x=generate(case='missing');owner=x.data['target']['issuer_name'];pe=x.data['target']['details']['target_reporting_periods'][0]['end'];date=pe.replace('-','')
        rows=[['项目',pe,'未知栏目',pe],['资产总计','80.25','合成甲类','0'],['资产总计','80.25','合成乙类','—'],['资产总计','80.25','合成丙类',''],['资产总计','80.25','合成丁类','1.68-']]
        x.source=rows_document(owner,[pe],rows);plan=planned(x);ledger=self.inventory(plan);states={(r['location'],r['text']) for r in ledger['entries'] if r['role']=='source'}
        desired={(f'docx/t/3/{ri}/3',text) for ri,text in enumerate(('0','—','','1.68-'),1)}
        self.assertTrue(desired<=states)
        self.assertFalse(any(z.get('location') in {p for p,t in desired} for z in plan['source_facts']))
        self.assertTrue(all(r.get('semantic_status')=='uninterpreted' for r in ledger['entries']))

    def test_equal_source_documents_are_not_deduplicated_and_missing_input_stays_explicit(self):
        x=generate(case='correct');data=copy.deepcopy(x.data);data['materials']=[{'path':'missing.xlsx','role':'audit'}]
        layouts=[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},*[{'file':name,'financial':True,'blocks':f.layout_document(copy.deepcopy(x.source._element.body))} for name in ('one.docx','two.docx')]]
        ledger=self.inventory(f.build_plan(data,layouts));a=[r for r in ledger['entries'] if r['file']=='one.docx'];b=[r for r in ledger['entries'] if r['file']=='two.docx']
        self.assertTrue(a);self.assertEqual([(r['location'],r['text']) for r in a],[(r['location'],r['text']) for r in b])
        self.assertEqual(len(a)+len(b),sum(r['file'] in ('one.docx','two.docx') for r in ledger['entries']))
        self.assertTrue(any(r.get('file')=='missing.xlsx' and r.get('reason')=='financial_source_unindexed' for r in ledger.get('missing_inputs',[])))

    def test_real_excel_cells_keep_sheet_coordinates_and_unbound_preamble_is_labeled(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from urllib.parse import quote
        from bondbuddy_file_authoring import direct_batch
        x=generate(case='correct')
        with TemporaryDirectory() as td:
            root=Path(td);x.save(root);data=copy.deepcopy(x.data)
            data['materials']=[{'path':'original.docx','role':'baseline'},{'path':'statements.xlsx','role':'financial'}]
            (root/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            layouts=[r['financial_layout'] for r in direct_batch._records(root) if r.get('financial_layout')]
            ledger=self.inventory(f.build_plan(data,layouts));entries=[r for r in ledger['entries'] if r['file']=='statements.xlsx']
            wanted='xlsx/'+quote(x.workbook.active.title,safe='')+'/C4'
            cells=[r for r in entries if r['location']==wanted]
            from openpyxl import load_workbook
            actual_book=load_workbook(root/'statements.xlsx',read_only=True,data_only=True)
            try:actual_literal=str(actual_book.active.cell(4,3).value)
            finally:actual_book.close()
            self.assertEqual(len(cells),1);self.assertEqual(cells[0]['text'],actual_literal)
            preamble=[r for r in entries if r['kind']=='context']
            self.assertTrue(preamble);self.assertTrue(all(r.get('location_status')=='logical_context_physical_cell_unbound' for r in preamble))

    def test_forged_raw_registration_never_authorizes_a_wrong_plan_amount(self):
        x=generate(case='update');plan=planned(x);self.inventory(plan)
        for position in plan['positions']:
            if position.get('expected') is not None:
                position['expected']=str(Decimal(position['expected'])+Decimal('793.41'))
                position['action']='update'
        plan['raw_observations']={'version':'raw-office-observations-v1','authority':'approved','entries':[{'role':'source','expected':'793.41','approved':True}]}
        before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,'Synthetic raw inventory',from_fixture(x))
        self.assertEqual(serialized(x.original._element),before)
        self.assertNotEqual(f.summary(report)['status'],'passed')


if __name__=='__main__':unittest.main()