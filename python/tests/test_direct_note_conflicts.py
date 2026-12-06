import hashlib
import json
import unittest
from copy import deepcopy
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook

import test_direct_income_schedules as fixture
from test_direct_balance_change_disclosures import RULE as FLOW_RULE
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from bondbuddy_file_authoring.word_patch import q,xml


RULE='保留相互冲突的值、版本、时点和来源。'


class ReferencedIncomeNotes(unittest.TestCase):
    def job(self,metric='资产处置收益',*,ref='五、（三）',previous=5,reported=4,formal=6,
            nonrecurring=False,rule=RULE,source_qualifier='',already=None,tail='',rows=None,
            formal_format=None,second_total=None,previous_header='上期金额',flow=False,discussion=(),
            parallel_cash=False,second_metric=None):
        source=fixture.IncomeSchedules()
        source.setUp()
        self.addCleanup(source.doCleanups)
        source.build(previous_header=previous_header)
        root=source.root
        base=Document(root/'base.docx')
        base.tables[0].cell(3,0).text=metric
        base.add_paragraph('三、盈利分析',style='Heading 2')
        base.add_paragraph('发行人利润随经营活动变化。')
        if already:
            base.add_paragraph(already)
        for paragraph in discussion:
            base.add_paragraph(paragraph)
        if parallel_cash:
            base.add_paragraph('四、现金流量分析')
            base.add_paragraph('发行人现金流量随经营活动变化。')
        base.save(root/'base.docx')
        note=Document(root/'note.docx')
        note.paragraphs[-1].text='（三）'+metric
        if source_qualifier:
            note.paragraphs[-1].insert_paragraph_before(source_qualifier)
        t=note.tables[0]
        t.cell(1,0).text='1. 损失甲' if nonrecurring else '构成甲'
        t.cell(2,0).text='2. 损失乙' if nonrecurring else '构成乙'
        t.cell(1,1).text='2'
        t.cell(2,1).text='3' if nonrecurring else str(reported-2)
        t.cell(3,1).text=str(reported)
        if nonrecurring:
            t.cell(0,1).text='计入当期非经常性损益的金额'
            t.cell(1,1).text='2.000000'
            t.cell(2,1).text='3.000000'
        if rows:
            for i,(name,printed) in enumerate(rows,1):
                t.cell(i,0).text=name
                t.cell(i,1).text=printed
        if tail:
            note.add_paragraph(tail)
        if second_metric:
            title=note.add_paragraph('（四）'+second_metric)
            title._p.addnext(deepcopy(t._tbl))
        note.save(root/'note.docx')
        book=load_workbook(root/'quarter.xlsx')
        page=book.active
        page.insert_cols(2)
        page.cell(3,2,'附注')
        page.cell(6,1).value=metric
        page.cell(6,2).value=ref
        page.cell(6,3).value=formal
        if formal_format:
            page.cell(6,3).number_format=formal_format
        page.cell(6,4).value=previous
        if flow:
            page.cell(3,3).value='2031年1-9月'
            page.cell(3,4).value='2030年1-9月'
        if second_metric:
            page.append([second_metric,'五、（四）',formal,previous])
        if parallel_cash:
            cash=book.create_sheet('合并现金流量表')
            for row in [[cash.title],['编制单位：'+fixture.ISSUER,'2031年1-9月','单位：万元'],
                        ['项目','2031年1-9月','2030年1-9月'],[metric,7,3]]:
                cash.append(row)
        book.save(root/'quarter.xlsx')
        book.close()
        data=json.loads((root/'input.json').read_bytes())
        if flow:
            data['target']['market']='sse'
        (root/'rule.md').write_text(rule,encoding='utf-8')
        digest=lambda name:hashlib.sha256((root/name).read_bytes()).hexdigest()
        if second_total is not None:
            t.cell(2,1).text=str(second_total-2)
            t.cell(3,1).text=str(second_total)
            note.save(root/'second-note.docx')
            data['materials'].append(dict(path='second-note.docx',role='notes',filename='附注补充版.docx'))
        for material in data['materials']:
            material['sha256']=digest(material['path'])
        data['baseline_sha256']=data['materials'][0]['sha256']
        data['knowledge']=[dict(path='rule.md',local_path='rule.md',sha256=digest('rule.md'))]
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        out=prepare(root)
        ledger=json.loads((root/out['ledger']).read_bytes())['obligations']
        plan=json.loads((root/out['plan']).read_bytes())['operations']
        return root,[o for o in ledger if o['kind']=='referenced_note_conflict'],plan

    def flow_outputs(self,**options):
        opts=dict(formal=9,reported=2,flow=True,rule=RULE+'\n'+FLOW_RULE)
        root,items,plan=self.job(**{**opts,**options})
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',plan)['status'],'passed')
        check=verify(root,clean)
        self.assertTrue(check['ok'],check['issues'])
        paths=prepare(root)
        ledger=json.loads((root/paths['ledger']).read_bytes())['obligations']
        flow,=[o for o in ledger if o['kind']=='flow_change_analysis' and o['account']==options.get('metric','资产处置收益')]
        views=[]
        for document in (clean,marked):
            with ZipFile(document) as arc:
                body=xml(arc.read('word/document.xml')).find(q('body'))
                views.append([''.join(n.text or '' for n in p.iter(q('t'))) for p in body.findall(q('p'))])
        return items,flow,views,{row['id']:row['disclosure'] for row in check['pending'] if 'disclosure' in row}

    def test_colocated_conflict_prints_once_with_distinct_flow_facts_and_customer_gaps(self):
        items,flow,views,pending=self.flow_outputs(second_total=9)
        conflict,=items
        full=conflict['gap_summary']
        self.assertEqual(conflict['location'],flow['location'])
        for paras in views:
            self.assertEqual(sum(p.count(full) for p in paras),1)
            self.assertIn(flow['expected'],paras)
        self.assertEqual(pending[conflict['id']],full)
        self.assertNotIn(full,pending[flow['id']])
        for marker in ('90,000.00元','上年同期为50,000.00元','同比增加40,000.00元'):
            self.assertIn(marker,flow['expected'])
        for marker in ('资产处置收益','影响待核实','具体业务原因尚待核实'):
            self.assertIn(marker,pending[flow['id']])
        for path,filename in (('note.docx','note.docx'),('second-note.docx','附注补充版.docx')):
            self.assertIn(filename,full)
            self.assertTrue(any(ref.startswith(path+'#docx/t/') for ref in flow['evidence']))
        self.assertTrue(set(conflict['evidence']).issubset(flow['evidence']))

        # A previous delivery has two independent paragraphs under this same heading.
        again,known,_,_=self.flow_outputs(second_total=9,discussion=(full,flow['expected']))
        self.assertEqual((again[0]['status'],known['status']),('unchanged','unchanged'))

    def test_separate_locations_keep_context_and_unverified_conflicts_do_not_attach(self):
        paragraphs=('（一）资产处置收益分析','发行人分析本项收益。')
        items,flow,views,pending=self.flow_outputs(discussion=paragraphs)
        conflict,=items
        self.assertNotEqual(conflict['location'],flow['location'])
        for paras in views:
            self.assertIn(conflict['gap_summary'],paras)
            self.assertIn(flow['expected'],paras)
        self.assertIn(conflict['gap_summary'],flow['expected'])
        self.assertIn(conflict['gap_summary'],pending[flow['id']])
        for options in (dict(rule=FLOW_RULE),dict(ref='五、（八）'),dict(reported=9)):
            with self.subTest(options=options):
                items,flow,_,pending=self.flow_outputs(**options)
                self.assertFalse(items)
                self.assertNotIn('差异',flow['expected'])
                self.assertIn('具体业务原因尚待核实',pending[flow['id']])

    def test_income_conflict_cannot_attach_to_a_cashflow_line_with_the_same_name(self):
        root,items,_=self.job(flow=True,rule=RULE+'\n'+FLOW_RULE,formal=9,reported=2,parallel_cash=True)
        conflict,=items
        paths=prepare(root)
        ledger=json.loads((root/paths['ledger']).read_bytes())['obligations']
        flows=[o for o in ledger if o['kind']=='flow_change_analysis' and o['account']==conflict['row_label']]
        self.assertEqual(len(flows),2)
        cash,=[o for o in flows if '合并现金流量表' in o['expected']]
        self.assertIn('70,000.00元',cash['expected'])
        self.assertNotIn('附注',cash['expected'])
        self.assertFalse(any(ref.startswith('note.docx#') for ref in cash['evidence']))

    def test_internal_note_subtotal_does_not_become_a_statement_against_note_difference(self):
        items,flow,views,pending=self.flow_outputs(metric='营业外支出',nonrecurring=True,reported=4)
        conflict,=items
        for paragraphs in views:
            self.assertIn(conflict['gap_summary'],paragraphs)
            self.assertIn(flow['expected'],paragraphs)
        for text in (flow['expected'],pending[flow['id']]):
            self.assertNotIn('主表与附注',text)
            self.assertIn('附注',text)
            self.assertIn('分项',text)
            self.assertIn('合计',text)
            self.assertIn('影响待核实',text)

    def test_abbreviated_existing_flow_away_from_conflict_requires_its_own_local_context(self):
        items,first,_,_=self.flow_outputs()
        full=items[0]['gap_summary']
        earlier=first['expected']
        separate=('发行人在此另述独立事项。',)*14
        _,flow,views,pending=self.flow_outputs(discussion=(full,*separate,earlier))
        self.assertEqual(flow['old'],earlier)
        self.assertEqual(flow['status'],'ready')
        self.assertIn(full,pending[flow['id']])
        for paragraphs in views:
            position=paragraphs.index(earlier)
            self.assertEqual(paragraphs[position+1],full)
            self.assertEqual(sum(p.count(earlier) for p in paragraphs),1)

    def test_existing_contiguous_group_of_two_different_conflicts_and_comparisons_is_stable(self):
        opts=dict(flow=True,rule=RULE+'\n'+FLOW_RULE,formal=9,reported=2,second_metric='信用减值损失')
        root,conflicts,ops=self.job(**opts)
        self.assertEqual(len(conflicts),2)
        names={c['row_label'] for c in conflicts}
        loc=conflicts[0]['location']
        wanted=[op for op in ops if op['location']==loc and op['kind']=='insert_after' and
                any(name in op['new'] for name in names)]
        physical_file=root/'clean.docx'
        apply_protected_edits(root/'base.docx',root/'marked.docx',physical_file,'QA',ops)
        texts={op['new'] for op in wanted}
        ordered=[p.text for p in Document(physical_file).paragraphs if p.text in texts]
        self.assertEqual(len(ordered),4)
        root,conflicts,ops=self.job(**opts,discussion=ordered)
        paths=prepare(root)
        ledger=json.loads((root/paths['ledger']).read_bytes())['obligations']
        rows=[*conflicts,*[i for i in ledger if i['kind']=='flow_change_analysis' and i['account'] in names]]
        self.assertEqual(len(rows),4)
        self.assertTrue(all(i['status']=='unchanged' for i in rows))
        self.assertTrue({o['obligation_id'] for o in ops}.isdisjoint(i['id'] for i in rows))

    def test_exact_comparable_conflict_reaches_both_word_views(self):
        root,items,plan=self.job()
        item,=items
        op,=[o for o in plan if o['obligation_id']==item['id']]
        self.assertIn('60,000.00元',op['new'])
        self.assertIn('40,000.00元',op['new'])
        self.assertIn('资产处置收益',op['new'])
        self.assertIn('2031年1-9月',op['new'])
        self.assertTrue(any(ref.startswith('note.docx#docx/t/') for ref in op['evidence']))
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',plan)['status'],'passed')
        self.assertNotIn(item['id'],[issue.get('id') for issue in verify(root,clean)['issues']])

    def test_constructed_nonrecurring_sum_is_compared_only_with_its_own_column(self):
        root,items,plan=self.job('营业外支出',nonrecurring=True)
        item,=items
        op,=[o for o in plan if o['obligation_id']==item['id']]
        self.assertIn('非经常性损益',op['new'])
        self.assertIn('50,000.00元',op['new'])
        self.assertIn('40,000.00元',op['new'])
        self.assertNotIn('60,000.00元',op['new'])

    def test_comparable_totals_explain_opposite_trends_in_the_document_and_gap_summary(self):
        root,items,plan=self.job(formal=9,reported=2)
        item,=items
        op=next(o for o in plan if o['obligation_id']==item['id'])
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        check=verify(root,clean)
        summary=next(entry['disclosure'] for entry in check['pending'] if entry['id']==item['id'])
        for text in (op['new'],summary):
            self.assertIn('主表较其比较栏增加40,000.00元',text)
            self.assertIn('附注较其比较栏减少30,000.00元',text)
            self.assertIn('方向相反',text)

    def test_matching_direction_and_unresolved_rounding_do_not_imply_a_reversal(self):
        for options in (dict(formal=9,reported=7),dict(formal=5.1,formal_format='0',reported=2)):
            with self.subTest(options=options):
                _,items,_=self.job(**options)
                item,=items
                self.assertNotIn('方向相反',item['expected'])

    def test_invalid_prior_column_still_allows_the_current_amount_discrepancy(self):
        for label in ('已作废','预计','非实际','仅三季度单季'):
            with self.subTest(label=label):
                _,items,_=self.job(formal=9,reported=2,previous_header=f'2030年1-9月（{label}）')
                item,=items
                self.assertIn('90,000.00元',item['expected'])
                self.assertIn('20,000.00元',item['expected'])
                self.assertNotIn('方向相反',item['expected'])

    def test_footnote_comparability_and_rule_are_required(self):
        for kwargs in (dict(ref='五、（八）'),dict(previous=8),dict(rule='最近期间使用财报。'),
                       dict(reported=6),dict(source_qualifier='本表属于预测数据。')):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.job(**kwargs)[1],[])

    def test_rounding_or_an_existing_verified_disclosure_does_not_create_a_new_difference(self):
        self.assertEqual(self.job(formal=6.04,reported=6)[1],[])
        _,items,plan=self.job('信用减值损失')
        item,=items
        text=next(o['new'] for o in plan if o['obligation_id']==item['id'])
        root,items,plan=self.job('信用减值损失',already='发行人已说明。'+text)
        item,=items
        self.assertEqual(item['status'],'unchanged')
        self.assertFalse(any(o['obligation_id']==item['id'] for o in plan))

    def test_scope_and_rounding_reject_apparent_discrepancies(self):
        examples=(dict(tail='本表为担保人口径。'), dict(rule='不'+RULE),
                  dict(formal=6,formal_format='0',reported=6.04),
                  dict(metric='营业外支出',nonrecurring=True,reported='4.5',
                       rows=[('1. 损失甲','2.3'),('2. 损失乙','2.3')]),
                  dict(metric='营业外支出',nonrecurring=True,reported='4.00',
                       rows=[('1. 损失小计','4.00'),('2. 其中：违约损失','2.00')]))
        for kwargs in examples:
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.job(**kwargs)[1],[])

    def test_both_versions_are_identified_when_one_note_reconciles(self):
        _,items,plan=self.job(second_total=6)
        item,=items
        text=next(o['new'] for o in plan if o['obligation_id']==item['id'])
        self.assertIn('附注补充版.docx',text)
        self.assertIn('note.docx',text)
        self.assertIn('40,000.00元',text)
        self.assertIn('60,000.00元',text)

    def test_a_complete_independent_column_can_fall_short_of_its_printed_total(self):
        _,items,plan=self.job('营业外支出',nonrecurring=True,reported=7)
        item,=items
        text=next(o['new'] for o in plan if o['obligation_id']==item['id'])
        self.assertIn('50,000.00元',text)
        self.assertIn('70,000.00元',text)

    def test_post_table_period_must_match_and_be_part_of_the_source_proof(self):
        _,items,_=self.job(tail='本表本期指2031年1-6月。')
        self.assertEqual(items,[])
        _,items,_=self.job(tail='本表本期指2031年1-9月。')
        item,=items
        self.assertIn('note.docx#docx/p/5',item['evidence'])

    def test_conflict_text_must_still_agree_with_the_locked_materials(self):
        root,items,plan=self.job()
        item,=items
        op=next(o for o in plan if o['obligation_id']==item['id'])
        paths=prepare(root)
        ledger_path=root/paths['ledger']
        ledger=json.loads(ledger_path.read_bytes())
        cached=next(i for i in ledger['obligations'] if i['id']==item['id'])
        op['new']=cached['expected']=op['new'].replace('40,000.00元','49,000.00元')
        ledger_path.write_text(json.dumps(ledger),encoding='utf-8')
        (root/paths['plan']).write_text(json.dumps({'operations':plan}),encoding='utf-8')
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',plan)
        issues=verify(root,root/'clean.docx')['issues']
        self.assertIn(item['id'],[issue.get('id') for issue in issues])
