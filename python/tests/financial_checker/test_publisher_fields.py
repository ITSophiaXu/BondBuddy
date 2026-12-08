"""C2 probes committed before implementation.

B/C1: publisher_declaration consumed adjacent form-code/unit metadata, so
source identity entity != issuer. All documents and values come from PR0.
"""
import unittest
from decimal import Decimal
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.fact_identity import declared_entity, UNKNOWN
from bondbuddy_file_authoring.direct_financial_review import _owner, OriginalReviewer


def declaration(x,form=True):
    owner=x.data['target']['issuer_name']
    code='财企'+str(int(x.data['target']['details']['target_reporting_periods'][0]['end'][:4])%17)+'表'
    return '编制单位：'+owner+'    '+(code+' ' if form else '')+'单位：万元'


def plan(x):
    return f.build_plan(x.data,[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}])


class PublisherFieldTests(unittest.TestCase):
    def test_publisher_stops_at_complete_adjacent_metadata_fields(self):
        for transform in ('identity','rename','scale','half','unit','precision','rows','columns'):
            x=generate(transform=transform);owner=x.data['target']['issuer_name']
            for form in (False,True):
                text=declaration(x,form)
                self.assertEqual(declared_entity([text],owner),(owner,True))
                self.assertEqual(_owner([text],owner),owner)

    def test_boundary_does_not_truncate_legal_name_or_resolve_conflicting_publishers(self):
        x=generate();owner=x.data['target']['issuer_name']
        legal=owner.replace('有限公司','单位服务有限公司')
        self.assertEqual(declared_entity(['编制单位：'+legal],owner),(legal,True))
        other=generate(seed=9191).data['target']['issuer_name']
        texts=[declaration(x),'编制单位：'+other]
        self.assertEqual(declared_entity(texts,owner),(UNKNOWN,True))
        self.assertIs(_owner(texts,owner),False)
        # An unknown suffix is retained as part of the declaration, never
        # guessed away by comparing a prefix with the requested issuer.
        extra='编制单位：'+owner+' 未识别限定'
        self.assertNotEqual(declared_entity([extra],owner)[0],owner)
        self.assertNotEqual(_owner([extra],owner),owner)

    def test_raw_source_review_and_repair_use_same_field_boundary(self):
        for mode in ('update','correct','missing','ambiguous'):
            for transform in ('identity','rename','scale','half','unit'):
                with self.subTest(mode=mode,transform=transform):
                    x=generate(case=mode,transform=transform);owner=x.data['target']['issuer_name']
                    x.source.paragraphs[0].text=declaration(x)
                    before=x.original.tables[0].cell(1,1).text
                    locked=plan(x);raw=from_fixture(x)
                    reviewer=OriginalReviewer(raw['materials'],owner)
                    if mode not in ('missing','ambiguous'):
                        self.assertTrue(any(k[0]==owner for k in reviewer.index))
                    f.repair_document(x.original._element,locked,'Synthetic C2',raw)
                    expected=x.answers['cell-0']['expected'] if mode in ('update','correct') else before
                    self.assertEqual(Decimal(f.table_layout(x.original.tables[0]._tbl)[1][1]['text'].replace(',','')),Decimal(expected.replace(',','')))


if __name__=='__main__':unittest.main()
