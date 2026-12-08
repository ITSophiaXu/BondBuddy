"""C3 tests-first: original report dates must bind relative source headers.

B independent source index had zero keys; missing period dominated descriptor
failures. Source facts and amounts here come exclusively from PR0 generation.
"""
import copy,unittest
from datetime import date
from decimal import Decimal
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer


def setup(transform='identity',case='update',anchor='single'):
    x=generate(transform=transform,case=case);end=x.data['target']['details']['target_reporting_periods'][0]['end'];d=date.fromisoformat(end)
    # Put declaration beyond a short front scan; no positional authority.
    heading=x.source.paragraphs[1]._p
    if anchor=='late':
        for _ in range(17):heading.addprevious(x.source.add_paragraph('合成报表编制说明。')._p)
    if anchor!='missing':
        title='报告期间：'+str(d.year)+'年1—'+str(d.month)+'月'
        heading.addprevious(x.source.add_paragraph(title)._p)
    if anchor=='ambiguous':
        title='报告期间：'+str(d.year-1)+'年1—'+str(d.month)+'月'
        heading.addprevious(x.source.add_paragraph(title)._p)
    if case!='missing':
        for cell in x.source.tables[0].rows[0].cells:
            if cell.text!='项目':cell.text='期末余额'
    return x,end


def locked(x):
    return f.build_plan(x.data,[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}])


class SourcePeriodContextTests(unittest.TestCase):
    def test_relative_period_source_facts_bind_from_original_report_context(self):
        for transform in ('identity','rename','scale','perturb','half','quarter','unit','precision','columns'):
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,end=setup(transform,case);before=copy.deepcopy(x.original._element)
                    plan=locked(x);reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
                    keys=[k for k in reviewer.index if k[2]=='资产总计' and k[10]==end]
                    self.assertEqual(bool(keys),case!='missing')
                    f.repair_document(x.original._element,plan,'Synthetic C3',from_fixture(x))
                    cols=0 if transform=='columns' else 1
                    actual=f.table_layout(x.original.tables[0]._tbl)[1][cols]['text']
                    old=f.table_layout(before.find(f.q('body')).find(f.q('tbl')))[1][cols]['text']
                    expected=x.answers['cell-0']['expected'] if case in ('update','correct') else old
                    self.assertEqual(Decimal(actual.replace(',','')),Decimal(expected.replace(',','')))

    def test_missing_or_conflicting_report_period_does_not_inherit_target_period(self):
        for anchor in ('missing','ambiguous'):
            x,end=setup(anchor=anchor)
            reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'],[{'end':end}])
            self.assertFalse(any(k[2]=='资产总计' and any(r['kind']=='cell' for r in rs) for k,rs in reviewer.index.items()),anchor)
            p=locked(x);self.assertFalse(any(r.get('expected') is not None and r.get('account')=='资产总计' for r in p['positions']))

    def test_report_declaration_is_not_limited_to_first_blocks(self):
        x,end=setup(anchor='late');self.assertGreater(next(i for i,p in enumerate(x.source.paragraphs) if p.text.startswith('报告期间')),12);reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        self.assertTrue(any(k[2]=='资产总计' and k[10]==end for k in reviewer.index))
        self.assertTrue(any(p.get('account')=='资产总计' and p.get('expected') is not None for p in locked(x)['positions']))

    def test_relative_prior_year_and_opening_columns_are_distinct(self):
        x,end=setup();d=date.fromisoformat(end);table=x.source.tables[0]
        table.add_column(table.columns[-1].width);table.add_column(table.columns[-1].width)
        for row in table.rows[1:]:row.cells[2].text=row.cells[1].text;row.cells[3].text=row.cells[1].text
        table.cell(0,2).text='上期余额';table.cell(0,3).text='年初余额'
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        # The generator also contains a valid older prose snapshot; its own
        # independent evidence must not be discarded by this cell probe.
        ends={k[10] for k,rs in reviewer.index.items() if k[2]=='资产总计' and any(r['kind']=='cell' for r in rs)}
        self.assertEqual(ends,{end,str(d.year-1)+end[4:],str(d.year-1)+'-12-31'})

    def test_same_cutoff_different_intervals_are_ambiguous(self):
        x,end=setup();d=date.fromisoformat(end)
        x.source.paragraphs[1]._p.addprevious(x.source.add_paragraph('报告期间：'+str(d.year)+'年7—'+str(d.month)+'月')._p)
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        self.assertFalse(any(k[2]=='资产总计' and any(r['kind']=='cell' for r in rs) for k,rs in reviewer.index.items()))
        self.assertFalse(any(p.get('account')=='资产总计' and p.get('expected') is not None for p in locked(x)['positions']))

    def test_a_point_cutoff_cannot_invent_a_current_flow_start(self):
        x,end=setup();d=date.fromisoformat(end)
        for p in x.source.paragraphs:
            if p.text.startswith('报告期间'):p.text='报告期间：'+str(d.year)+'年'+str(d.month)+'月'+str(d.day)+'日'
            if '发行人合并资产负债表' in p.text:p.text='发行人合并利润表 单位：万元'
        x.source.tables[0].cell(0,1).text='本期金额';x.source.tables[0].cell(1,0).text='营业收入'
        from bondbuddy_file_authoring.direct_financial_review import scan
        rows=scan(x.source._element,x.data['target']['issuer_name'])
        first=x.source._element.body.index(x.source.tables[0]._tbl)
        selected=[r for r in rows if r['kind']=='cell' and r['block']==first and r['row']==1]
        self.assertTrue(selected);self.assertTrue(all(r['key'] is None for r in selected))

    def test_financial_approval_sentence_cannot_replace_the_declared_report_coverage(self):
        x,end=setup();d=date.fromisoformat(end)
        x.source.paragraphs[1]._p.addprevious(x.source.add_paragraph('本财务报表于'+str(d.year+1)+'年4月1日经董事会批准。')._p)
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        self.assertTrue(any(k[2]=='资产总计' and k[10]==end for k in reviewer.index))
        self.assertTrue(any(p.get('account')=='资产总计' and p.get('expected') is not None for p in locked(x)['positions']))

    def test_event_or_entity_dates_are_not_report_period_declarations(self):
        for mode in ('event','entity'):
            x,end=setup(anchor='missing');d=date.fromisoformat(end)
            text='发行人于'+str(d.year)+'年'+str(d.month)+'月成立。' if mode=='event' else '虚构'+str(d.year)+'年'+str(d.month)+'月有限公司'
            x.source.paragraphs[1]._p.addprevious(x.source.add_paragraph(text)._p)
            reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
            self.assertFalse(any(k[2]=='资产总计' and any(r['kind']=='cell' for r in rs) for k,rs in reviewer.index.items()),mode)


if __name__=='__main__':unittest.main()
