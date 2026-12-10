import copy
from collections import Counter
from decimal import Decimal
import unittest
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.fact_identity import identity_key
from bondbuddy_file_authoring.financial.source_structure import logical_tables,value_state
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature


def note(case='correct',transform='identity',split=None,nested=False,named=False,serial=False,values=None):
    x=generate(case='correct',transform=transform)
    pe=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(pe[:4]);old=f'{year-1}'+pe[4:]
    a=Decimal(str(x.workbook.active.cell(4,3).value));u='亿元' if transform=='unit' else '万元'
    names=['性质甲','性质乙','合计']
    if named:names=[x.data['target']['issuer_name']+'虚构甲公司',x.data['target']['issuer_name']+'虚构乙公司','合计']
    if nested:names[1]='    其中：'+names[1]
    raw=values or [[a,a/7,a-a/7],[a/2,a/11,a/2-a/11],[a+a/2,a/7+a/11,a+a/2-a/7-a/11]]
    if nested and values is None:raw[2]=list(raw[0])
    raw=[[v if isinstance(v,str) else f'{v:.2f}' for v in row] for row in raw]
    for doc in (x.original,x.source):
        for node in list(doc._element.body):
            if node.tag!=f.q('sectPr'):doc._element.body.remove(node)
        doc.add_paragraph(x.data['target']['issuer_name']);doc.add_paragraph('第五节 财务信息')
    def add(doc,period,rows,continuation=False,header=True):
        doc.add_paragraph('发行人合并其他应收款按性质明细'+('（续）' if continuation else '')+' 单位：'+u)
        t=doc.add_table(rows=2 if header else 0,cols=5 if serial else 4)
        if header:
            offset=1 if serial else 0
            if serial:t.cell(0,0).text='序号';t.cell(1,0).text='序号'
            t.cell(0,offset).text='项目';t.cell(0,offset).merge(t.cell(1,offset))
            t.cell(0,offset+1).text=period;t.cell(0,offset+1).merge(t.cell(0,offset+3))
            for c,label in enumerate(('账面余额','坏账准备','账面价值'),offset+1):t.cell(1,c).text=label
        for number,(name,vals) in enumerate(rows,1):
            cells=t.add_row().cells;offset=1 if serial else 0
            if serial:cells[0].text=str(number)
            cells[offset].text=name
            for cell,text in zip(cells[offset+1:],vals):cell.text=text
        return t
    original_rows=list(zip(names,raw))
    if case=='update':original_rows=[(name,[f'{Decimal(value)/2:.2f}' if f.decimal(value) is not None else value for value in row]) for name,row in original_rows]
    target=add(x.original,pe,original_rows)
    if case!='missing':
        if split:
            add(x.source,pe,list(zip(names,raw))[:split]);add(x.source,pe,list(zip(names,raw))[split:],True,header=transform!='omitted_header')
        else:add(x.source,pe,list(zip(names,raw)))
        if case=='ambiguous':
            add(x.source,pe,[(name,[f'{Decimal(v)*3:.2f}' if f.decimal(v) is not None else v for v in row]) for name,row in zip(names,raw)])
    x.data['source_reporting_periods']=[{'end':pe}]
    return x,target,raw


def plan_for(x):
    layouts=[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
             {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}]
    return f.build_plan(x.data,layouts)


def fact_set(plan):
    return Counter((identity_key(r['identity']),r['value']) for r in plan['source_facts'])


class SourceStructureTests(unittest.TestCase):
    def test_multirow_spanned_header_paths_preserve_distinct_measures(self):
        x,_,_=note();plan=plan_for(x)
        self.assertEqual(len(plan['source_facts']),9)
        self.assertEqual({r['identity']['measure'] for r in plan['source_facts']},{'gross','allowance','carrying'})
        self.assertTrue(all(r['identity']['members'] for r in plan['source_facts']))
        self.assertEqual(len({identity_key(r['identity']) for r in plan['source_facts']}),9)

    def test_note_continuations_repeat_or_omit_headers_without_losing_hierarchy(self):
        for transform in ('identity','rename','scale','perturb','unit','annual','half','quarter','omitted_header'):
            for nested in (False,True):
                for split in (1,2):
                    with self.subTest(transform=transform,nested=nested,split=split):
                        whole,_,_=note(transform=transform,nested=nested)
                        divided,_,_=note(transform=transform,nested=nested,split=split)
                        self.assertEqual(fact_set(plan_for(whole)),fact_set(plan_for(divided)))

    def test_numbered_parent_child_rows_cross_continuations_without_double_counting(self):
        for labels in (('一、性质甲','（一）性质乙'),('1. 性质甲','1.1 性质乙')):
            x,target,raw=note('update',split=1);raw[2]=list(raw[0])
            for doc in (x.original,x.source):
                for table in doc.tables:
                    for row in table.rows[2:]:
                        if row.cells[0].text=='性质甲':row.cells[0].text=labels[0]
                        elif row.cells[0].text=='性质乙':row.cells[0].text=labels[1]
                        elif row.cells[0].text=='合计':
                            for ci,value in enumerate(raw[0],1):row.cells[ci].text=f'{Decimal(value)/(2 if doc is x.original else 1):.2f}'
            plan=plan_for(x)
            self.assertTrue(any(r['identity']['members']==('性质甲','性质乙') for r in plan['source_facts']))
            report=f.repair_document(x.original._element,plan,'Synthetic structure',from_fixture(x))
            self.assertEqual(report['wrong']+report['missing'],0)
            self.assertEqual([[f.decimal(c['text']) for c in row[1:]] for row in f.table_layout(target._tbl)[2:]],[[Decimal(v) for v in row] for row in raw])

    def test_four_modes_write_only_independently_proved_cells_and_are_reversible(self):
        for case in ('update','correct','missing','ambiguous'):
            for transform,nested in ((t,n) for t in ('identity','omitted_header','unit','rename') for n in (False,True)):
                with self.subTest(case=case,transform=transform,nested=nested):
                    x,target,raw=note(case,transform,split=1,nested=nested);plan=plan_for(x);before=copy.deepcopy(x.original._element)
                    report=f.repair_document(x.original._element,plan,'Synthetic structure',from_fixture(x))
                    if case=='update':
                        rows=f.table_layout(target._tbl)
                        self.assertEqual([[f.decimal(c['text']) for c in row[1:]] for row in rows[2:]],[[Decimal(v) for v in row] for row in raw])
                    else:self.assertEqual(serialized(before),serialized(x.original._element))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,'Synthetic structure')),signature(before))
                    first=serialized(x.original._element);f.repair_document(x.original._element,plan,'Synthetic structure',from_fixture(x))
                    self.assertEqual(first,serialized(x.original._element))
                    self.assertEqual(len(plan['positions']),report['total'])

    def test_subject_names_sequence_columns_and_member_changes_do_not_alias(self):
        for serial in (False,True):
            x,_,_=note(named=True,serial=serial)
            plan=plan_for(x);members={tuple(r['identity']['members']) for r in plan['source_facts']}
            self.assertEqual(len(members),3)
            self.assertTrue(any(x.data['target']['issuer_name'] in m[0] for m in members))
            self.assertEqual(len(plan['source_facts']),9)

    def test_publisher_and_named_members_keep_opaque_legal_identifiers(self):
        for prefix in ('合并','担保人','子公司','有息','账面余额','其中','小计'):
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(prefix=prefix,case=case):
                    x,target,raw=note(case,split=1,named=True);old=x.data['target']['issuer_name'];name=prefix+old
                    x.data['target']['issuer_name']=name
                    for doc in (x.original,x.source):
                        for p in doc.paragraphs:p.text=p.text.replace(old,name).replace('发行人合并',name+'合并')
                        for table in doc.tables:
                            for row in table.rows:
                                for cell in row.cells:cell.text=cell.text.replace(old,name)
                    target.cell(2,0).text='（一） '+target.cell(2,0).text
                    plan=plan_for(x);before=serialized(x.original._element)
                    report=f.repair_document(x.original._element,plan,'Synthetic structure',from_fixture(x))
                    if case=='update':
                        self.assertEqual(report['wrong']+report['missing'],0)
                        self.assertEqual([[f.decimal(c['text']) for c in row[1:]] for row in f.table_layout(target._tbl)[2:]],[[Decimal(v) for v in row] for row in raw])
                    else:self.assertEqual(before,serialized(x.original._element))

    def test_declared_subject_axis_adds_members_without_changing_the_account(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        x,_,_=note();owner=x.data['target']['issuer_name'];pe=x.data['target']['details']['target_reporting_periods'][0]['end']
        source=x.source
        source.add_paragraph('发行人合并租赁负债按主体明细 单位：万元')
        t=source.add_table(rows=3,cols=3)
        for row,values in zip(t.rows,[['公司名称','科目',pe+'账面余额'],[owner+'虚构甲公司','租赁负债','0'],[owner+'虚构乙公司','租赁负债','0']]):
            for cell,text in zip(row.cells,values):cell.text=text
        plan=plan_for(x);facts=[r for r in plan['source_facts'] if r['identity']['account']=='租赁负债']
        self.assertEqual(len(facts),2)
        self.assertTrue(all(r['identity']['subject_kind']=='member' and r['identity']['members']==(r['identity']['member_subject'],) for r in facts))
        reviewer=OriginalReviewer(from_fixture(x)['materials'],owner)
        self.assertEqual(len([k for k in reviewer.index if k[2]=='租赁负债']),2)

    def test_member_legal_word_boundaries_never_collapse_distinct_subjects(self):
        for case in ('update','correct','missing','ambiguous'):
            x,target,raw=note(case)
            owner='Synthetic Publisher Ltd';x.data['target']['issuer_name']=owner
            x.original.paragraphs[0].text=owner;x.source.paragraphs[0].text='编制单位：'+owner
            for doc in (x.original,x.source):
                for table in doc.tables:
                    table.cell(2,0).text='AB C Ltd';table.cell(3,0).text='A BC Ltd'
            plan=plan_for(x)
            if case!='missing':
                members={tuple(r['identity']['members']) for r in plan['source_facts']}
                self.assertIn(('AB C Ltd',),members);self.assertIn(('A BC Ltd',),members)
            before=serialized(x.original._element)
            report=f.repair_document(x.original._element,plan,'Synthetic structure',from_fixture(x))
            if case=='update':
                self.assertEqual(report['wrong']+report['missing'],0)
                self.assertEqual([[f.decimal(c['text']) for c in row[1:]] for row in f.table_layout(target._tbl)[2:]],[[Decimal(v) for v in row] for row in raw])
            else:self.assertEqual(before,serialized(x.original._element))

    def test_row_and_measure_column_permutations_preserve_fact_identity(self):
        x,_,_=note();expected=fact_set(plan_for(x));table=x.source.tables[0]._tbl
        for row in table.findall(f.q('tr'))[1:]:
            cells=row.findall(f.q('tc'))
            for cell in cells:row.remove(cell)
            for index in (0,3,1,2):row.append(cells[index])
        rows=table.findall(f.q('tr'));table.remove(rows[3]);table.insert(table.index(rows[2]),rows[3])
        self.assertEqual(expected,fact_set(plan_for(x)))

    def test_repeated_headers_keep_semantics_and_changed_header_measure_is_pending(self):
        x,_,_=note();expected=fact_set(plan_for(x));table=x.source.tables[0]._tbl
        headers=[copy.deepcopy(r) for r in table.findall(f.q('tr'))[:2]]
        data=table.findall(f.q('tr'))[3]
        for row in headers:table.insert(table.index(data),row)
        self.assertEqual(expected,fact_set(plan_for(x)))
        cell=headers[1].findall(f.q('tc'))[1]
        f.Patcher(x.source._element,False).patch(cell.find(f.q('p')),f.paragraph_text(cell.find(f.q('p'))),'账面价值')
        plan=plan_for(x)
        self.assertTrue(any('sections_unresolved' in reason for reason in plan['unresolved']))
        self.assertTrue(all(p['expected'] is None for p in plan['positions']))

    def test_explicit_member_column_tree_uses_names_as_identifiers(self):
        x,_,_=note();owner=x.data['target']['issuer_name'];source=x.source
        for node in list(source._element.body):
            if node.tag!=f.q('sectPr'):source._element.body.remove(node)
        source.add_paragraph(owner);source.add_paragraph('发行人合并其他应收款按主体明细 单位：万元')
        t=source.add_table(rows=4,cols=3)
        pe=x.data['target']['details']['target_reporting_periods'][0]['end'];a=Decimal(str(x.workbook.active.cell(4,3).value))
        company=str(int(pe[:4])+9)+'年度'+owner+'虚构甲公司'
        rows=[['项目','主体','主体'],['项目',company,owner+'虚构乙公司'],['项目',pe+'账面余额',pe+'账面余额'],['性质甲',str(a),str(a/2)]]
        for row,values in zip(t.rows,rows):
            for cell,value in zip(row.cells,values):cell.text=value
        plan=plan_for(x);facts=plan['source_facts']
        self.assertEqual(len(facts),2)
        self.assertTrue(all(r['period']==pe for r in facts))
        self.assertEqual(len({identity_key(r['identity']) for r in facts}),2)
        self.assertTrue(any(company in r['identity']['members'] for r in facts))
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        reviewer=OriginalReviewer(from_fixture(x)['materials'],owner)
        self.assertEqual(len(reviewer.index),2)

    def test_inconsistent_nested_period_headers_are_not_overwritten_by_the_deepest_date(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        x,_,_=note();pe=x.data['target']['details']['target_reporting_periods'][0]['end'];other=str(int(pe[:4])+1)+pe[4:]
        for cell,measure in zip(x.source.tables[0].rows[1].cells[1:],('账面余额','坏账准备','账面价值')):cell.text=other+measure
        plan=plan_for(x)
        self.assertFalse(plan['source_facts'])
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        self.assertFalse(reviewer.index)

    def test_explicit_note_flow_interval_is_not_lost_when_the_account_is_not_in_a_flow_alias_list(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        x,_,_=note();source=x.source;pe=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(pe[:4])
        for node in list(source._element.body):
            if node.tag!=f.q('sectPr'):source._element.body.remove(node)
        source.add_paragraph(x.data['target']['issuer_name']);source.add_paragraph('发行人合并其他收益按性质明细 单位：万元')
        a=Decimal(str(x.workbook.active.cell(4,3).value));t=source.add_table(rows=2,cols=2)
        for row,values in zip(t.rows,[['项目',f'{year}年第二季度本期发生额'],['性质甲',f'{a:.2f}']]):
            for cell,text in zip(row.cells,values):cell.text=text
        facts=plan_for(x)['source_facts'];self.assertEqual(len(facts),1)
        self.assertEqual(facts[0]['start'],f'{year}-04-01');self.assertEqual(facts[0]['identity']['start'],f'{year}-04-01')
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        self.assertEqual(len(reviewer.index),1);self.assertEqual(next(iter(reviewer.index))[9],f'{year}-04-01')

    def test_zero_blank_dash_unparsed_and_real_conflicts_remain_distinct(self):
        x,_,_=note(values=[['0','','—'],['无法辨认','-','0'],['','—','0']]);plan=plan_for(x)
        self.assertTrue({'zero','blank','dash','unparsed'}<={p['state'] for p in plan['source_value_states']})
        self.assertTrue(all(r['value']=='0' or Decimal(r['value'])==0 for r in plan['source_facts']))
        x,_,_=note('ambiguous');plan=plan_for(x)
        self.assertEqual(len(plan['source_facts']),18)
        self.assertTrue(all(r['value_state']=='conflict' for r in plan['source_facts']))
        self.assertTrue(all(p['expected'] is None for p in plan['positions']))
        x.data['materials'].append({'path':'missing-synthetic.docx','role':'notes'})
        self.assertIn('source_missing',{s['state'] for s in plan_for(x)['source_value_states']})

    def test_unit_conflicts_and_unproven_continuations_cannot_inherit(self):
        x,_,_=note(split=1)
        table=x.source.tables[-1];row=table.add_row();row.cells[0].text='单位：元';row.cells[1].text='单位：亿元'
        plan=plan_for(x)
        self.assertTrue(any('unit_declaration_conflict' in reason for reason in plan['unresolved']))
        self.assertTrue(any(p['expected'] is None for p in plan['positions']))
