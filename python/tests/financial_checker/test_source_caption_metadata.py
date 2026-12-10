"""C11 tests first: publisher and unit metadata do not replace report purpose.

Origin: raw C10 source rejection trace found the compiler/publisher line selected
as table title, although the preceding explicit statement title was intact.
"""
import unittest
from decimal import Decimal
from .fixtures import TRANSFORMS
from .test_statement_item_identity import probe
from .test_incomplete_scope import locked
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan


def prepared(transform='identity',case='update',role='balance',metadata='publisher'):
    x,col,_,amount,before=probe(role,transform,'correct' if case=='correct' else case)
    issuer=x.data['target']['issuer_name'];measure='亿元' if transform=='unit' else '万元'
    for table in list(x.source.tables):
        text={'publisher':'编制单位：'+issuer,'unit':'单位：'+measure,'combined':'单位名称：'+issuer+' 单位：'+measure}[metadata]
        table._tbl.addprevious(x.source.add_paragraph(text)._p)
    return x,col,amount,before


def verdict(x,col,amount):
    x.original.tables[0].cell(1,col).text=format(amount,'f');sources=originals(x.data['target']['issuer_name'],x.source)
    reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);reviewer.bind_original(x.original._element)
    record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
    return reviewer.verdict(record)


class SourceCaptionTests(unittest.TestCase):
    def test_four_cases_all_statement_roles_and_transformations(self):
        for transform in TRANSFORMS:
            for role in ('balance','income','cash'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,role=role,case=case):
                        x,col,amount,before=prepared(transform,case,role);plan=locked(x)
                        f.repair_document(x.original._element,plan,'Synthetic caption review',originals(x.data['target']['issuer_name'],x.source))
                        actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)
                        self.assertEqual(verdict(x,col,amount)=='independently_verified',case in ('update','correct'))

    def test_unit_and_combined_metadata_preserve_explicit_purpose(self):
        for metadata in ('unit','combined'):
            for role in ('balance','income','cash'):
                with self.subTest(metadata=metadata,role=role):
                    x,col,amount,_=prepared(role=role,metadata=metadata)
                    self.assertEqual(verdict(x,col,amount),'independently_verified')

    def test_substantive_intervening_caption_ends_the_previous_report_role(self):
        for text in ('其他事项明细','单位政策明细','资产负债表附注明细'):
            with self.subTest(caption=text):
                x,col,amount,_=prepared();x.source.tables[0]._tbl.addprevious(x.source.add_paragraph(text)._p)
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_foreign_or_conflicting_publisher_is_not_discarded_with_metadata(self):
        for conflict in (False,True):
            with self.subTest(conflict=conflict):
                x,col,amount,_=prepared();other=x.data['target']['issuer_name']+'虚构分部'
                meta=x.source.add_paragraph('编制单位：'+other)._p;x.source.tables[0]._tbl.addprevious(meta)
                if not conflict:
                    old=meta.getprevious();old.getparent().remove(old)
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_metadata_without_a_report_caption_does_not_invent_a_role(self):
        x,col,amount,_=prepared();x.source.paragraphs[2].text='一般说明'
        self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_caption_and_publisher_entity_claims_cannot_override_each_other(self):
        x,col,amount,_=prepared();other=x.data['target']['issuer_name'].replace('有限公司','虚构分部有限公司')
        x.source.paragraphs[2].text=other+'合并资产负债表 单位：万元'
        self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_metadata_recovery_does_not_promote_a_note_containing_a_statement_name(self):
        x,col,amount,_=prepared()
        for doc in (x.original,x.source):doc.tables[0].cell(1,1-col).text='资产总计'
        x.source.paragraphs[2].text='发行人合并资产负债表附注明细 单位：万元'
        self.assertNotEqual(verdict(x,col,amount),'independently_verified')
