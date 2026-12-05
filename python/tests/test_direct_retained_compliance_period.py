import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_component_share import grid


ISSUER = '合成南桦实业有限公司'
CLAIM = '报告期内，发行人不存在重大违法违规行为，不存在因重大违法违规行为受到行政处罚或受到刑事处罚等情况。'
SIGNING = '经核查，截至本募集说明书签署之日，发行人合法合规经营情况核查如下：'
CHECK = '经查询，截至本募集说明书签署之日，未发现发行人被列入严重失信主体名单。'
RULE = '不把历史“无重大事项”当作当期证据。'
KIND = 'retained_compliance_period'


class CompliancePeriod(unittest.TestCase):
    def job(self, *, draft=CLAIM, term='最近两年及一期', entries=(), note='', extra='', role='other',
            rule=RULE, heading='（三）发行人合法合规经营情况', duplicate='', scope=''):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        baseline = Document()
        baseline.add_heading('释义',level=1)
        baseline.add_paragraph('在本募集说明书中，除非文中另有所指，下列词语具有如下含义：')
        grid(baseline,[['发行人/本公司','指',ISSUER],[term,'指','2033年度、2034年度和2035年1-6月']])
        baseline.add_paragraph(heading)
        if scope:
            baseline.add_paragraph(scope)
        baseline.add_paragraph(draft+SIGNING)
        if duplicate:
            baseline.add_paragraph(duplicate)
        baseline.add_paragraph('1、失信被执行人情况核查')
        baseline.add_paragraph(CHECK)
        baseline.save(root/'draft.docx')
        book=Workbook()
        sheet=book.active
        sheet.title='合并利润表'
        for row in (('合并利润表',),('编制单位：'+ISSUER,'2035年1-9月','单位：万元'),
                    ('项目','本期金额','上期金额'),('营业收入',23,20)):
            sheet.append(row)
        book.save(root/'current.xlsx')
        book.close()
        notes=Document()
        notes.add_paragraph(ISSUER+'2035年1-9月财务报表附注')
        notes.add_paragraph('财务报表附注')
        if note:
            notes.add_paragraph(note)
        notes.save(root/'notes.docx')
        (root/'method.md').write_text(rule,encoding='utf-8')
        def pin(name,role):
            return dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest())
        before=[dict(end=d,scope='consolidated') for d in ('2033-12-31','2034-12-31','2035-06-30')]
        after=[*before[:-1],dict(end='2035-09-30',scope='consolidated')]
        original=pin('draft.docx','historical')
        original.update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        mats=[original,pin('current.xlsx','audit'),pin('notes.docx','audit')]
        if entries:
            evidence=Document()
            for line in entries:
                evidence.add_paragraph(line)
            evidence.save(root/'evidence.docx')
            mats.append(pin('evidence.docx',role))
        if extra:
            evidence=Workbook()
            evidence.active.append([extra])
            evidence.save(root/'evidence.xlsx')
            evidence.close()
            mats.append(pin('evidence.xlsx',role))
        data=dict(input_hash='5'*64,baseline_path='draft.docx',baseline_sha256=original['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=after)),
                  materials=mats,knowledge=[dict(local_path='method.md',sha256=pin('method.md','knowledge')['sha256'])])
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        items=json.loads((root/paths['ledger']).read_bytes())['obligations']
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        return root,[i for i in items if i['kind']==KIND],ops

    def test_histories_are_preserved_while_only_the_relative_period_is_qualified(self):
        root,items,ops=self.job()
        self.assertEqual(len(items),1)
        item=items[0]
        self.assertEqual(item['old'],CLAIM+SIGNING)
        self.assertTrue(item['disclosed_gap'])
        for phrase in ('2035年6月30日','2035年7-9月','重大违法违规行为','行政处罚','刑事处罚','待核实'):
            self.assertIn(phrase,item['expected'])
            self.assertIn(phrase,item['gap_summary'])
        for path in ('draft.docx#docx/t/','current.xlsx#xlsx/','notes.docx#docx/p/','method.md#text/'):
            self.assertTrue(any(r.startswith(path) for r in item['evidence']),path)
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'draft.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'draft.docx',marked,clean,'QA',ops)['status'],'passed')
        lines=[p.text for p in Document(clean).paragraphs]
        self.assertEqual(lines[lines.index(item['old'])+1],item['expected'])
        self.assertEqual(lines.count(CHECK),1)
        checked=verify(root,clean)
        self.assertTrue(checked['ok'],checked['issues'])
        self.assertEqual([x['disclosure'] for x in checked['pending'] if x['id']==item['id']],[item['gap_summary']])
        document=Document(clean)
        next(p for p in document.paragraphs if p.text==item['expected']).text='全部已核实。'
        document.save(clean)
        self.assertFalse(verify(root,clean)['ok'])

    def test_positive_negative_and_partial_materials_are_bound_to_actual_facts(self):
        negative='2035年1-9月，'+ISSUER+'不存在重大违法违规行为，不存在因重大违法违规行为受到行政处罚或受到刑事处罚等情况。'
        _,items,_=self.job(entries=['法律意见书',negative])
        self.assertEqual(len(items),1)
        self.assertFalse(items[0]['disclosed_gap'])
        self.assertIn('evidence.docx#docx/p/1',items[0]['evidence'])
        for reason in ('重大违法违规行为','行政处罚','刑事处罚'):
            self.assertIn(reason,items[0]['expected'])
        self.assertNotIn('待核实',items[0]['expected'])
        partial='2035年7-9月，'+ISSUER+'未受到刑事处罚。'
        _,items,_=self.job(extra=partial)
        self.assertIn('未受到刑事处罚',items[0]['expected'])
        self.assertIn('行政处罚',items[0]['gap_summary'])
        self.assertTrue(any(ref.startswith('evidence.xlsx#xlsx/') for ref in items[0]['evidence']))
        _,items,_=self.job(entries=['法律意见书',negative],extra='2035年7-9月，'+ISSUER+'存在重大违法违规行为。')
        self.assertIn('不一致',items[0]['gap_summary'])
        _,items,_=self.job(note='2035年7-9月，本公司存在重大违法违规行为。')
        self.assertIn('存在重大违法违规行为',items[0]['expected'])
        self.assertIn('行政处罚',items[0]['gap_summary'])

    def test_other_subjects_windows_roles_and_conditions_do_not_supply_a_current_negative(self):
        phrase=ISSUER+'不存在重大违法违规行为。'
        for options in (dict(entries=['法律意见书','2035年1-6月，'+phrase]),
                        dict(entries=['法律意见书','2035年9月，'+phrase]),
                        dict(entries=['法律意见书','2035年7-9月，合成别家有限公司不存在重大违法违规行为。']),
                        dict(entries=['示例','2035年7-9月，'+phrase]),
                        dict(entries=['法律意见书','2035年7-9月，如'+phrase]),
                        dict(entries=['法律意见书','2035年7-9月，'+phrase],role='reference')):
            with self.subTest(options=options):
                _,items,_=self.job(**options)
                self.assertTrue(items[0]['disclosed_gap'])
                self.assertNotIn('evidence.docx#docx/p/1',items[0]['evidence'])
        for options in (dict(draft=CLAIM.replace('报告期内','截至本募集说明书签署之日')),
                        dict(draft=CLAIM.replace('发行人','发行人董事')),
                        dict(draft='如果'+CLAIM),dict(draft='文件记载：“'+CLAIM+'”'),
                        dict(heading='（三）担保人合法合规经营情况'),dict(rule='无关文字'),
                        dict(term='参考项目报告期'),dict(scope='本节所称报告期指2034年度。')):
            with self.subTest(options=options):
                self.assertEqual(self.job(**options)[1],[])

    def test_an_existing_attached_qualification_is_idempotent(self):
        _,first,_=self.job(term='报告期')
        self.assertEqual(len(first),1)
        _,again,ops=self.job(term='报告期',duplicate=first[0]['expected'])
        self.assertEqual([x['status'] for x in again],['unchanged'])
        self.assertFalse(any(op['obligation_id']==again[0]['id'] for op in ops))

    def test_multiple_periods_and_single_day_events(self):
        body='，'+ISSUER+'不存在重大违法违规行为。'
        _,items,_=self.job(entries=['法律意见书','2035年7-8月'+body,'2035年9月'+body])
        self.assertIn('本次材料载明发行人不存在重大违法违规行为',items[0]['expected'])
        self.assertIn('行政处罚',items[0]['gap_summary'])
        _,items,_=self.job(entries=['法律意见书','2035年7月'+body,'2035年9月'+body])
        self.assertIn('是否存在重大违法违规行为',items[0]['expected'])
        _,items,_=self.job(entries=['法律意见书','2035年8月7日，'+ISSUER+'存在重大违法违规行为。'])
        self.assertIn('本次材料载明发行人存在重大违法违规行为',items[0]['expected'])
