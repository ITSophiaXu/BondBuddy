import hashlib
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import Workbook

from bondbuddy_file_authoring.direct_note_period_limits import Printed, independent_source
from bondbuddy_file_authoring.direct_obligations import Facts


class FormulaCurrencyWitness(unittest.TestCase):
    day='2034-09-30'
    owner='合成西海实业有限公司'

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name).resolve()
        path=root/'statement.xlsx'
        book=Workbook()
        ws=book.active
        ws.title='income'
        self.rows={}
        self.printed=Decimal('4321987.62')
        tail=str(self.printed-Decimal('0.00000001'))
        displays=[
            ('tail',tail,r'_ * #,##0.00_ ;_ * \-#,##0.00_ ;_ * "-"??_ ;_ @_ '),
            ('cent',str(self.printed-Decimal('0.01')),'0.00'),('fraction',str(self.printed-Decimal('0.00001')),'0.00'),
            ('mini','2.61999999','0.00'),('coarse',tail,'0.0'),
            ('general',tail,'General'),('percent',tail,'0.00%'),
            ('scaled',tail,'0.00,'),('scientific',tail,'0.00E+00'),
            ('literal',tail,'0.00'),('negative','-'+tail,'#,##0.00;(#,##0.00)'),
            ('more_precision',tail,'0.00000000'),
        ]
        for r,(name,raw,fmt) in enumerate(displays,1):
            c=ws.cell(r,1,float(raw) if name=='literal' else '=B1')
            c.number_format=fmt
            self.rows[name]=(c.coordinate,raw)
        buffer=BytesIO()
        book.save(buffer)
        ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        with ZipFile(buffer) as archive, ZipFile(path,'w') as stored:
            for entry in archive.infolist():
                data=archive.read(entry.filename)
                if entry.filename=='xl/worksheets/sheet1.xml':
                    sheet=ET.fromstring(data)
                    for address,raw in self.rows.values():
                        sheet.find(f'.//{ns}c[@r="{address}"]/{ns}v').text=raw
                    data=ET.tostring(sheet,encoding='utf-8')
                stored.writestr(entry,data)
        self.sources=SimpleNamespace(root=root,data={'materials':[{'path':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}]})
        self.field=Printed('notes.docx','本期','2034年1-6月','投资收益','投资收益','合计','本期金额',
                           self.printed,'元',('notes.docx#docx/t/4/2/1',))

    def resolve(self,name,note=None,**change):
        address,raw=self.rows[name]
        fact=dict(key='投资收益',source=f'statement.xlsx#xlsx/income/{address}',value=raw,unit='元',
                  issuer=self.owner,scope='consolidated',period=self.day,period_kind='flow',topic='income',
                  unique_column=True,issuer_statement_evidence=['statement.xlsx#xlsx/income/B1'])
        fact.update(change)
        facts=Facts([fact],self.owner)
        facts.component_shares=self.sources
        return independent_source(facts,note or self.field,self.day)

    def test_explicit_format_and_formula_cache_can_corroborate_only_a_tiny_currency_tail(self):
        self.assertEqual(self.resolve('tail'),'statement.xlsx#xlsx/income/A1')
        self.assertTrue(self.resolve('negative',replace(self.field,value=-self.field.value)))
        self.assertTrue(self.resolve('tail',replace(self.field,value=self.printed/10_000,unit='万元')))
        self.assertIsNone(self.resolve('tail',unit='千元'))
        for name in ('cent','fraction','coarse','general','percent','scaled','scientific','literal','more_precision'):
            with self.subTest(name=name):
                self.assertIsNone(self.resolve(name))
        self.assertIsNone(self.resolve('mini',replace(self.field,value=Decimal('2.62'))))
        self.assertIsNone(self.resolve('tail',replace(self.field,value=self.printed-Decimal('0.00000002'))))
        self.assertIsNone(self.resolve('tail',replace(self.field,value=Decimal('4321987.6'))))
        self.assertIsNone(self.resolve('tail',value=str(self.printed+Decimal('0.00000001'))))
        for changes in (dict(period='2034-06-30'),dict(issuer='另一家公司'),dict(scope='parent'),
                        dict(period_kind='point'),dict(unit='%'),dict(key='其他收益')):
            with self.subTest(changes=changes):
                self.assertIsNone(self.resolve('tail',**changes))
        self.assertIsNone(self.resolve('tail',replace(self.field,caption='投资收益分产品')))
