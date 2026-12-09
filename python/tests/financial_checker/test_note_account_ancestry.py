"""C30 tests first: literal note account ancestors, never nearby-text guesses.

Origin: the independent source funnel has note rows with explicit measurement,
period and scope but no account after a generic child caption or earlier table.
These answers use PR0 Decimal parameters; no private document or plan oracle.
"""
import copy,unittest
from decimal import Decimal
from docx import Document
from docx.shared import Twips
from .fixtures import generate,TRANSFORMS,SCALES
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.word_patch import q,serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions

AUTHOR='Synthetic note ancestry'


def note_fixture(transform='identity',case='update',mode=None):
    x=generate(transform=transform,case='correct');issuer=x.data['target']['issuer_name']
    end=x.data['target']['details']['target_reporting_periods'][0]['end'];year,month,day=end.split('-')
    u='亿元' if transform=='unit' else '万元';places=4 if transform=='precision' else 2
    amount=Decimal(str(x.workbook.active.cell(4,3).value)).quantize(Decimal(1).scaleb(-places))
    old=amount if case=='correct' else (amount/3).quantize(Decimal(1).scaleb(-places))
    members=['合成性质甲','合成性质乙']
    if transform=='members':members.append(issuer+'虚构成员')
    if transform=='rename':members=['替换性质丙','替换性质丁']
    if transform=='rows':members.reverse()
    period=year+'年'+str(int(month))+'月'+str(int(day))+'日'
    if transform=='width':period=''.join(chr(ord(c)+0xfee0) if '0'<=c<='9' else c for c in period)
    x.original=Document();x.source=Document();chosen=None
    def table(doc,labels,value,header=True):
        t=doc.add_table(rows=0,cols=2)
        if header:
            for values in (('项目',period),('项目','账面余额')):
                for c,v in zip(t.add_row().cells,values):c.text=v
        for label in labels:
            cells=t.add_row().cells;cells[0].text=label;cells[1].text=format(value if label==members[0] else amount*2,'f')
        if transform=='columns':
            for row in t._tbl.findall(q('tr')):row.append(row.findall(q('tc'))[0])
        return t
    for doc in (x.original,x.source):
        doc.add_paragraph(issuer)
        if transform=='sections':doc.add_paragraph('第一节 业务介绍','Heading 1')
        doc.add_paragraph('第二节 财务信息','Heading 1')
        if transform=='tables':
            doc.add_paragraph('其他说明');t=doc.add_table(rows=1,cols=1);t.cell(0,0).text='合成非财务文本'
    x.original.add_paragraph('发行人合并其他应收款按性质构成 单位：'+u)
    target=table(x.original,members,old)
    if mode=='foreign_ancestor':x.source.add_paragraph('虚构独立财务所有者有限公司','Heading 1')
    if mode=='foreign_role_ancestor':x.source.add_paragraph('第三节 子公司财务附注','Heading 1')
    if mode in ('parent_scope_ancestor','ancestor_scope_conflict'):x.source.add_paragraph('第三节 母公司财务附注','Heading 1')
    heading=x.source.add_paragraph('一、其他应收款','Heading 2')
    if mode=='no_ancestor':heading.text='一、其他事项'
    elif mode=='plain_text':heading.text='其他应收款';heading.style='Normal'
    elif mode=='not_bare':heading.text='一、其他应收款与其他事项'
    elif mode=='peer_boundary':x.source.add_paragraph('二、其他事项','Heading 2')
    elif mode=='conflicting_ancestor':x.source.add_paragraph('（一）存货','Heading 3')
    # Account scope must survive this table boundary by heading structure.
    x.source.add_paragraph('编制说明');t=x.source.add_table(rows=1,cols=1);t.cell(0,0).text='合成说明'
    rank='Heading 4' if mode=='conflicting_ancestor' else 'Heading 3'
    caption='（一）发行人合并按性质分类明细 单位：'+u
    if transform=='alias':caption='（一）发行人合并性质构成明细 单位：'+u
    if transform=='ordinal':heading.text='17、其他应收款';caption='29、发行人合并按性质分类明细 单位：'+u
    if mode=='parent_scope_ancestor':caption=caption.replace('合并','')
    if mode in ('population_missing','population_header','population_ancestor'):caption=caption.replace('合并','')
    if mode=='population_ancestor':
        for paragraph in x.source.paragraphs:
            if paragraph.text=='第二节 财务信息':paragraph.text='第二节 合并财务信息'
    if mode=='qualifier':caption=caption.replace('按性质','按账龄')
    if mode=='foreign':caption=caption.replace('发行人','虚构独立所有者有限公司')
    if mode=='scope':caption=caption.replace('合并','母公司')
    if mode=='scope_conflict':caption=caption.replace('合并','合并及母公司')
    count=2 if case=='ambiguous' else 1
    for ordinal in range(count):
        x.source.add_paragraph(caption,rank)
        labels=['合成不相关性质'] if case=='missing' else members
        first=labels[1:] if transform in ('continued','omitted_header') else labels
        t=table(x.source,first,amount*(ordinal+1));chosen=t
        if mode=='measurement':t.cell(1,0 if transform=='columns' else 1).text='待确认计量'
        if mode=='period':t.cell(0,0 if transform=='columns' else 1).text='待确认期间'
        if mode=='unit':
            for p in x.source.paragraphs:p.text=p.text.replace('单位：'+u,'')
        if transform in ('continued','omitted_header'):
            x.source.add_paragraph('续表');table(x.source,labels[:1],amount*(ordinal+1),transform!='omitted_header')
    if mode=='population_header':
        for part in x.source.tables:
            for row in part.rows:
                for cell in row.cells:
                    if cell.text==period:cell.text=period+' 合并'
    return x,target,amount,old


def locked(x):
    return f.build_plan(x.data,[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}])


def original_record(x,target):
    block=x.original._element.body.index(target._tbl);col=0 if target.cell(0,0).text!='项目' else 1
    return next(r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True)
        if r['kind']=='cell' and r['block']==block and r['row']==2 and r['cell']==col)


class NoteAccountAncestryTests(unittest.TestCase):
    def test_independent_raw_note_ancestry_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,target,amount,old=note_fixture(transform,case);record=original_record(x,target)
                    reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
                    proved={**record,'value':amount*SCALES['亿元' if transform=='unit' else '万元']}
                    self.assertIsNotNone(record['key'],'Target identity must be independently complete before testing ancestry')
                    self.assertEqual(reader.verdict(proved)=='independently_verified',case in ('update','correct'))

    def test_primary_raw_note_ancestry_four_outcomes_reversible_and_idempotent(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,target,amount,old=note_fixture(transform,case);before=copy.deepcopy(x.original._element);plan=locked(x)
                    pos=next(p for p in plan['positions'] if p['kind']=='cell' and (p.get('old') or {}).get('row')==2)
                    self.assertEqual(pos.get('expected') is not None,case in ('update','correct'))
                    f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));col=0 if transform=='columns' else 1
                    actual=f.decimal(f.table_layout(x.original.tables[0 if transform!='tables' else 1]._tbl)[2][col]['text'])
                    self.assertEqual(actual,amount if case in ('update','correct') else old)
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(before))
                    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

    def test_no_plain_nearby_or_qualified_account_and_no_cross_peer_or_conflicting_parent(self):
        for mode in ('no_ancestor','plain_text','not_bare','peer_boundary','conflicting_ancestor','qualifier','foreign','scope','scope_conflict','measurement','period','unit'):
            with self.subTest(mode=mode):
                x,target,amount,old=note_fixture(mode=mode);record=original_record(x,target)
                reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
                self.assertNotEqual(reader.verdict({**record,'value':amount*SCALES['万元']}),'independently_verified')
                pos=next(p for p in locked(x)['positions'] if p['kind']=='cell' and (p.get('old') or {}).get('row')==2)
                self.assertIsNone(pos.get('expected'))

    def test_ancestor_entity_and_population_cannot_be_overridden_by_a_generic_caption(self):
        for transform in TRANSFORMS:
            for mode in ('foreign_ancestor','foreign_role_ancestor','parent_scope_ancestor','ancestor_scope_conflict'):
                with self.subTest(transform=transform,mode=mode):
                    x,target,amount,old=note_fixture(transform=transform,mode=mode);record=original_record(x,target)
                    reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
                    self.assertNotEqual(reader.verdict({**record,'value':amount*SCALES['亿元' if transform=='unit' else '万元']}),'independently_verified')
                    pos=next(p for p in locked(x)['positions'] if p['kind']=='cell' and (p.get('old') or {}).get('row')==2)
                    self.assertIsNone(pos.get('expected'))

    def test_new_account_proof_needs_explicit_population_in_header_or_bounded_ancestry(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                for form in ('population_missing','population_header','population_ancestor'):
                    with self.subTest(transform=transform,case=case,form=form):
                        x,target,amount,old=note_fixture(transform=transform,case=case,mode=form);record=original_record(x,target)
                        reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
                        expected=form!='population_missing' and case in ('update','correct')
                        self.assertEqual(reader.verdict({**record,'value':amount*SCALES['亿元' if transform=='unit' else '万元']})=='independently_verified',expected)
                        pos=next(p for p in locked(x)['positions'] if p['kind']=='cell' and (p.get('old') or {}).get('row')==2)
                        self.assertEqual(pos.get('expected') is not None,expected)

    def test_requested_period_and_poisoned_plan_cannot_supply_missing_source_proof(self):
        for mode in ('no_ancestor','period','measurement'):
            x,target,amount,old=note_fixture(mode=mode);before=serialized(x.original._element);plan=locked(x)
            for position in plan['positions']:
                if position['kind']=='cell':position.update(action='update',expected=str(amount*SCALES['万元']))
            f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(before,serialized(x.original._element),mode)


if __name__=='__main__':unittest.main()