"""C4 probes: original XLSX preamble cells must keep their field boundaries."""
import json,unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from .fixtures import generate,TRANSFORMS
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch


def prepare(transform='identity',case='update'):
    x=generate(transform=transform,case=case);ws=x.workbook.active
    end=x.data['target']['details']['target_reporting_periods'][0]['end']
    ws.cell(1,1,'编制单位：'+x.data['target']['issuer_name'])
    ws.cell(1,2,end[:4]+'年1—'+str(int(end[5:7]))+'月')
    ws.cell(1,3,'单位：'+('亿元' if transform=='unit' else '万元'))
    if case=='missing':ws.delete_rows(4,4)
    if case=='ambiguous':
        other=x.workbook.copy_worksheet(ws);other.title='合并资产负债表（另列）'
        for row in other.iter_rows(min_row=4):
            if row[2].value is not None:row[2].value*=2
    return x


def locked(x,folder):
    x.save(folder);x.data['materials']=[{'path':'original.docx','role':'historical'},{'path':'statements.xlsx','role':'financial'}]
    (Path(folder)/'input.json').write_text(json.dumps(x.data,ensure_ascii=False),encoding='utf-8')
    layouts=[r['financial_layout'] for r in direct_batch._records(Path(folder)) if r.get('financial_layout')]
    return f.build_plan(x.data,layouts),layouts


class SpreadsheetPreambleTests(unittest.TestCase):
    def test_preamble_boundaries_restore_source_identity_without_guessing(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case),TemporaryDirectory() as folder:
                    x=prepare(transform,case);numeric=0 if transform=='columns' else 1;label=1-numeric
                    initial=f.table_layout(x.original.tables[0]._tbl);before=initial[1][numeric]['text'];account=f.account(initial[1][label]['text'])
                    plan,layouts=locked(x,folder)
                    ps=[p for p in plan['positions'] if p.get('account')==account]
                    self.assertTrue(ps)
                    if case in ('update','correct'):
                        self.assertTrue(any(p.get('expected') is not None for p in ps))
                    f.repair_document(x.original._element,plan,'Synthetic C4',originals(x.data['target']['issuer_name'],x.workbook))
                    actual=f.table_layout(x.original.tables[0]._tbl)[1][numeric]['text']
                    expected=x.answers['cell-0']['expected'] if case in ('update','correct') else before
                    self.assertEqual(Decimal(actual.replace(',','')),Decimal(expected.replace(',','')))

    def test_layout_preserves_preamble_values_and_physical_cell_coordinates(self):
        with TemporaryDirectory() as folder:
            x=prepare();plan,layouts=locked(x,folder);source=next(l for l in layouts if l['file']=='statements.xlsx')
            paragraphs=[b['text'] for b in source['blocks'] if b['kind']=='p']
            self.assertIn(x.workbook.active.cell(1,1).value,paragraphs)
            self.assertIn(x.workbook.active.cell(1,2).value,paragraphs)
            self.assertIn(x.workbook.active.cell(1,3).value,paragraphs)
            self.assertTrue(all(r['location'].startswith('xlsx/') for r in plan['source_facts']))
            self.assertTrue(any(r['location'].endswith('/C4') for r in plan['source_facts']))

    def test_foreign_publisher_and_unlabelled_unit_are_not_replaced_by_target_intent(self):
        for mode in ('foreign','missing_unit'):
            with self.subTest(mode=mode),TemporaryDirectory() as folder:
                x=prepare();ws=x.workbook.active
                if mode=='foreign':ws.cell(1,1,'编制单位：'+generate(seed=9191).data['target']['issuer_name'])
                else:ws.cell(1,3,'');ws.cell(2,1,'')
                plan,_=locked(x,folder)
                self.assertFalse(any(p.get('expected') is not None and p.get('account')=='资产总计' for p in plan['positions']))


if __name__=='__main__':unittest.main()
