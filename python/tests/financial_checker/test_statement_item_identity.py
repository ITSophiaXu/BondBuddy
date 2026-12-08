"""C5 tests-first: report-role namespaces must not erase explicit row concepts.

Origin: B/C4 financial_identity_unknown in explicit main statements. Synthetic
labels are generated from PR0 names, never a production account allowlist.
"""
import copy,unittest,unicodedata
from decimal import Decimal
from docx.table import Table
from .fixtures import generate,TRANSFORMS
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.fact_identity import make_identity,UNKNOWN


def probe(role,transform,case):
    x=generate(transform=transform,case='correct');numeric=0 if transform=='columns' else 1;label_col=1-numeric
    name='合成会计项'+x.data['target']['issuer_name'][2:6]
    label='（一）'+name if transform=='ordinal' else name
    title={'balance':'合并资产负债表','income':'合并利润表','cash':'合并现金流量表'}[role]
    caption='发行人'+title+' 单位：'+('亿元' if transform=='unit' else '万元')
    for doc in (x.original,x.source):
        table=doc.tables[0];table.cell(1,label_col).text=label
        for row in list(table.rows)[2:]:table._tbl.remove(row._tr)
        seen=False
        for node in list(doc._element.body):
            if node is table._tbl:seen=True;continue
            if seen and node.tag!=f.q('sectPr'):doc._element.body.remove(node)
        doc.paragraphs[-1].text=caption
    source_amount=Decimal(unicodedata.normalize('NFKC',x.source.tables[0].cell(1,numeric).text).replace(',',''))
    if case!='correct':x.original.tables[0].cell(1,numeric).text=format(source_amount/2,'f')
    before=Decimal(x.original.tables[0].cell(1,numeric).text.replace(',',''))
    if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if case=='ambiguous':
        clone=copy.deepcopy(x.source.tables[0]._tbl);paragraph=x.source.add_paragraph(caption);paragraph._p.addnext(clone)
        Table(clone,x.source._body).cell(1,numeric).text=format(source_amount*2,'f')
    return x,numeric,name,source_amount,before


def locked(x):
    return f.build_plan(x.data,[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}])


class StatementItemIdentityTests(unittest.TestCase):
    def test_explicit_non_enumerated_statement_rows_have_four_cases_and_transformations(self):
        for role in ('balance','income','cash'):
            for transform in TRANSFORMS:
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(role=role,transform=transform,case=case):
                        x,numeric,name,amount,before=probe(role,transform,case);plan=locked(x)
                        p=next(p for p in plan['positions'] if p['kind']=='cell')
                        if case in ('update','correct'):
                            self.assertEqual(p['identity']['account'],name)
                            self.assertEqual(p['identity']['measure'],'carrying' if role=='balance' else 'flow')
                            self.assertIsNotNone(p['expected'])
                        f.repair_document(x.original._element,plan,'Synthetic C5',from_fixture(x))
                        actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][numeric]['text'].replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)

    def test_unbound_duplicate_source_for_a_new_statement_concept_is_not_discarded(self):
        for transform in ('identity','columns'):
            with self.subTest(transform=transform):
                x,numeric,name,amount,before=probe('cash',transform,'update')
                clone=copy.deepcopy(x.source.tables[0]._tbl)
                paragraph=x.source.add_paragraph(x.source.paragraphs[-1].text);paragraph._p.addnext(clone)
                table=Table(clone,x.source._body);table.cell(0,numeric).text='';table.cell(1,numeric).text=format(amount*2,'f')
                plan=locked(x)
                f.repair_document(x.original._element,plan,'Synthetic incomplete peer',from_fixture(x))
                actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][numeric]['text'].replace(',',''))
                self.assertEqual(actual,before)

    def test_measurement_disclaimer_is_not_a_literal_account_but_recognition_names_are(self):
        for label,pending in (('尚未确定口径的分类项目',True),('未确认融资费用',False)):
            with self.subTest(pending=pending):
                x,numeric,name,amount,before=probe('balance','identity','update')
                x.original.tables[0].cell(1,1-numeric).text=label;x.source.tables[0].cell(1,1-numeric).text=label
                plan=locked(x)
                self.assertEqual(any(p.get('expected') is not None for p in plan['positions']),not pending)

    def test_an_unrelated_namespace_or_note_cannot_claim_statement_identity(self):
        x,numeric,name,amount,before=probe('cash','identity','correct')
        table=next(b for b in f.layout_document(x.original._element.body) if b['kind']=='t')
        field=f.fields(table,default_unit='万元')[0]
        wrong={**field,'account':'unrelated/'+name}
        self.assertEqual(make_identity(table,wrong,issuer=x.data['target']['issuer_name'])['account'],UNKNOWN)
        note={**table,'family':'analysis:','title':'发行人按类别构成'}
        self.assertEqual(make_identity(note,{**field,'account':name},issuer=x.data['target']['issuer_name'])['account'],UNKNOWN)

    def test_an_unproven_parent_path_is_not_erased_by_namespace_normalization(self):
        x,numeric,name,amount,before=probe('cash','identity','correct')
        table=next(b for b in f.layout_document(x.original._element.body) if b['kind']=='t')
        field=f.fields(table,default_unit='万元')[0]
        ident=make_identity(table,{**field,'row_members':('合成父项',name)},issuer=x.data['target']['issuer_name'])
        self.assertTrue(ident['account']==UNKNOWN or ident.get('members'))

    def test_a_named_member_and_structural_row_are_not_new_statement_accounts(self):
        for label in ('entity','附注序号','subset','subset_ordinal'):
            x,numeric,name,amount,before=probe('cash','identity','update')
            value=x.data['target']['issuer_name'] if label=='entity' else '其中：'+name if label=='subset' else '（一）其中：'+name if label=='subset_ordinal' else label
            x.original.tables[0].cell(1,1-numeric).text=value;x.source.tables[0].cell(1,1-numeric).text=value
            plan=locked(x)
            self.assertFalse(any(p.get('expected') is not None for p in plan['positions']))


if __name__=='__main__':unittest.main()
