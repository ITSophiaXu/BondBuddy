"""C25 tests-first: bind an explicit source calendar opening without guessing a period opening.

Origin: source-side balance comparisons with a known report year still veto
complete facts because their calendar opening is unbound. A real counterexample
disproved the initial assumption that an opening can corroborate an unqualified
historical closing. Bind its date while preserving a distinct observation basis.
The oracle is the generator amount, never the primary expected or a source index.
Missing/conflicting years, events, ambiguous period openings and adjusted or
noncalendar coverage remain pending. Only synthetic materials are used.
"""
import copy, unittest
from docx.table import Table
from financial_checker.fixtures import TRANSFORMS, SCALES
from financial_checker.test_statement_item_identity import probe
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer, scan
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import resolve_revisions, signature
AUTHOR = 'Synthetic calendar opening'

def prepared(transform='identity', case='update', scope='consolidated', form='年初-{}', mode=None):
    x, col, _, amount, before = probe('balance', transform, 'correct' if case == 'correct' else 'update')
    current = x.data['target']['details']['target_reporting_periods'][0]['end']
    year = int(current[:4])
    wanted = str(year - 1) + '-12-31'
    if mode == 'noncalendar':
        wanted = str(year) + '-03-31'
        current = str(year) + '-09-30'
    own = '合并' if scope == 'consolidated' else '母公司'
    for doc in (x.original, x.source):
        doc.paragraphs[-1].text = '发行人' + own + '资产负债表 单位：' + ('亿元' if transform == 'unit' else '万元')
        doc.tables[0].cell(0, col).text = wanted
    x.data['target']['details']['target_reporting_periods'] = [{'start': wanted[:4] + '-01-01', 'end': wanted}]
    x.data['source_reporting_periods'] = [{'start': wanted[:4] + '-01-01', 'end': wanted}]
    declaration = x.source.add_paragraph('报告期间：' + current)._p
    x.source.paragraphs[0]._p.addnext(declaration)
    plan = f.build_plan(x.data, [{'file': 'original.docx', 'blocks': f.layout_document(x.original._element.body)}, {'file': 'notes.docx', 'financial': True, 'blocks': f.layout_document(x.source._element.body)}])
    x.source.tables[0].cell(0, col).text = form.format(own)
    if case == 'missing':
        x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if case == 'ambiguous':
        clone = copy.deepcopy(x.source.tables[0]._tbl)
        x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone)
        Table(clone, x.source._body).cell(1, col).text = format(amount * 3, 'f')
    if mode == 'missing':
        declaration.getparent().remove(declaration)
    elif mode == 'event':
        declaration.find(f.q('r')).find(f.q('t')).text = '成立日期：' + current
    elif mode == 'conflict':
        declaration.addnext(x.source.add_paragraph('报告期间：' + str(year + 1) + '-12-31')._p)
    elif mode == 'noncalendar':
        declaration.find(f.q('r')).find(f.q('t')).text = '报告期间：' + str(year) + '年4—9月'
    return (x, col, amount, before, plan)

class CalendarOpeningTests(unittest.TestCase):

    def test_source_calendar_opening_cannot_corroborate_a_historical_closing(self):
        for transform in TRANSFORMS:
            for scope in ('consolidated', 'parent'):
                for case in ('update', 'correct', 'missing', 'ambiguous'):
                    with self.subTest(transform=transform, scope=scope, case=case):
                        x, col, amount, before, plan = prepared(transform, case, scope)
                        baseline = copy.deepcopy(x.original._element)
                        reader = OriginalReviewer(from_fixture(x)['materials'], x.data['target']['issuer_name'])
                        record = next((r for r in scan(x.original._element, x.data['target']['issuer_name'], target=True) if r['kind'] == 'cell' and r['row'] == 1 and (r['cell'] == col)))
                        measure = '亿元' if transform == 'unit' else '万元'
                        self.assertEqual(record['unit'], measure)
                        proven = {**record, 'value': amount * SCALES[measure]}
                        self.assertNotEqual(reader.verdict(proven), 'independently_verified')
                        f.repair_document(x.original._element, plan, AUTHOR, from_fixture(x))
                        self.assertEqual(f.decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text']), before)
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element), False, AUTHOR)), signature(baseline))
                        saved = serialized(x.original._element)
                        f.repair_document(x.original._element, plan, AUTHOR, from_fixture(x))
                        self.assertEqual(saved, serialized(x.original._element))

    def test_period_opening_missing_year_conflicts_events_and_adjustments_remain_pending(self):
        for transform in ('identity', 'columns', 'unit'):
            for mode, form in (('missing', '年初-{}'), ('conflict', '年初-{}'), ('event', '年初-{}'), ('period', '期初-{}'), ('adjustment', '年初（{}，调整后）'), ('noncalendar', '年初余额')):
                with self.subTest(transform=transform, mode=mode):
                    x, col, amount, before, plan = prepared(transform, form=form, mode=mode)
                    saved = serialized(x.original._element)
                    f.repair_document(x.original._element, plan, AUTHOR, from_fixture(x))
                    self.assertEqual(saved, serialized(x.original._element))
if __name__ == '__main__':
    unittest.main()
