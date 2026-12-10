"""C13 tests first: verified original paragraph lineage survives outline edits.

Origin: the frozen real replay has sourced unique prose references rejected by
section/relative anchors after tracked layout changes. No private text is used.
"""
import copy, unittest
from io import BytesIO
from lxml import etree as E
from .fixtures import TRANSFORMS
from .test_period_binding import period_document, document_plan, point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import Patcher, serialized
from bondbuddy_file_authoring.check import resolve_revisions, signature

AUTHOR='Synthetic paragraph lineage'


def prepared(case='update', transform='identity', mode='normal'):
    x,_,amount,old,end,previous,unit=period_document(case,transform)
    plan=document_plan(x);original=copy.deepcopy(x.original._element)
    stream=BytesIO();x.original.save(stream)
    sources={**from_fixture(x),'baseline':{'name':'original.docx','content':stream.getvalue()}}
    paragraph=x.original.paragraphs[-1]._p
    text=f.paragraph_text(paragraph)
    text=text.replace('发行人资产总计为','发行人披露的资产总计金额为')
    if mode=='foreign':text=text.replace('发行人披露的','其他公司披露的')
    if mode=='scope':text=text.replace('发行人披露的','发行人母公司披露的')
    if mode=='limit':text=text.replace('资产总计金额','受限资产总计金额')
    if mode=='measure':text=text.replace('资产总计金额','资产总计变动额')
    if mode=='unit':text=text.replace(unit,'元' if unit!='元' else '万元')
    if mode=='period':text=text.replace(point(previous if case!='correct' else end),point(str(int(end[:4])-4)+end[4:]))
    if mode=='duplicate':text+=' '+text
    Patcher(x.original._element,True,AUTHOR).patch(paragraph,f.paragraph_text(paragraph),text)
    # A true tracked inserted heading changes both the path and raw block index.
    heading=E.Element(f.q('p'));props=E.SubElement(E.SubElement(heading,f.q('pPr')),f.q('rPr'))
    E.SubElement(props,f.q('ins'),{f.q('author'):AUTHOR,f.q('id'):'801'})
    E.SubElement(E.SubElement(heading,f.q('r')),f.q('t')).text='一、经营与财务概况'
    paragraph.addprevious(heading)
    if mode=='deleted_peer':
        # A paragraph removed in the accepted view must not shift the raw map.
        peer=E.Element(f.q('p'));props=E.SubElement(E.SubElement(peer,f.q('pPr')),f.q('rPr'))
        E.SubElement(props,f.q('del'),{f.q('author'):AUTHOR,f.q('id'):'802'})
        E.SubElement(E.SubElement(peer,f.q('r')),f.q('t')).text='独立结构说明。'
        # It belongs to the original too; freeze an equivalent rejection view.
        paragraph.addprevious(peer)
        baseline=resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)
        from zipfile import ZipFile
        destination=BytesIO()
        with ZipFile(BytesIO(sources['baseline']['content'])) as source,ZipFile(destination,'w') as archive:
            for name in source.namelist():archive.writestr(name,serialized(baseline) if name=='word/document.xml' else source.read(name))
        sources['baseline']['content']=destination.getvalue();original=baseline
        # Rebuild the plan against that actual immutable body block order.
        layouts=[{'file':'original.docx','blocks':f.layout_document(baseline.find(f.q('body')))},
                 {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}]
        plan=f.build_plan(x.data,layouts)
    return x,paragraph,amount,unit,end,plan,original,sources


class ProseOriginTests(unittest.TestCase):
    def test_four_outcomes_all_transformations_and_reversible_idempotent_delivery(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,p,amount,unit,end,plan,original,sources=prepared(case,transform)
                    before=serialized(p);report=f.repair_document(x.original._element,plan,AUTHOR,sources);p=x.original.paragraphs[-1]._p
                    prose=[v for v in report['positions'] if v['kind']=='prose']
                    if case=='update':
                        self.assertTrue(prose)
                        self.assertTrue(all(v['verdict']=='correct' for v in prose),[(v['verdict'],v.get('reason')) for v in prose])
                        self.assertIn(f'{amount:,.2f}'+unit,f.paragraph_text(p));self.assertIn(point(end),f.paragraph_text(p))
                    else:self.assertEqual(before,serialized(p))
                    self.assertIn('公司于',f.paragraph_text(p));self.assertIn('签发文件',f.paragraph_text(p))
                    self.assertEqual(len(plan['positions']),report['total'])
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    self.assertNotIn(b'bb-private-prose-origin',serialized(x.original._element))
                    first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(first,serialized(x.original._element))

    def test_claim_changes_missing_proof_and_competing_references_cannot_use_lineage(self):
        for mode in ('foreign','scope','limit','measure','unit','period','duplicate','no_baseline','broken_rejection','forged_marker'):
            with self.subTest(mode=mode):
                x,p,_,_,_,plan,_,sources=prepared(mode=mode)
                if mode=='no_baseline':sources.pop('baseline')
                if mode=='broken_rejection':x.original.paragraphs[0].text='未被修订记录覆盖的不同主体声明'
                if mode=='forged_marker':
                    sources.pop('baseline');p.set('bb-private-prose-origin',str(next(v['block'] for v in plan['positions'] if v['kind']=='prose')))
                before=serialized(p);f.repair_document(x.original._element,plan,AUTHOR,sources);p=x.original.paragraphs[-1]._p
                self.assertEqual(before,serialized(p))

    def test_accepted_deleted_peer_does_not_change_raw_block_binding(self):
        x,p,amount,unit,_,plan,original,sources=prepared(mode='deleted_peer')
        report=f.repair_document(x.original._element,plan,AUTHOR,sources);p=x.original.paragraphs[-1]._p
        self.assertIn(f'{amount:,.2f}'+unit,f.paragraph_text(p))
        self.assertTrue(all(v['verdict']=='correct' for v in report['positions'] if v['kind']=='prose'))
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_global_shared_citation_guard_still_applies(self):
        x,p,_,_,_,plan,_,sources=prepared()
        entry=copy.deepcopy(next(v for v in plan['positions'] if v['kind']=='prose'));entry['id']+=':another-frozen-requirement';plan['positions'].append(entry)
        from bondbuddy_file_authoring.financial.narrative_types import inventory
        plan['inventory']=inventory(plan['positions'])
        before=serialized(p);report=f.repair_document(x.original._element,plan,AUTHOR,sources);p=x.original.paragraphs[-1]._p
        self.assertEqual(before,serialized(p))
        self.assertTrue(all(v['location_status']=='ambiguous' for v in report['positions'] if v['kind']=='prose'))

