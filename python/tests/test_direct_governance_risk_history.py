import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection as word


ISSUER = '合成文旅发展有限公司'
EVENT = '2033年5月12日，根据股东的人事通知，沈平不再担任发行人董事长职务。'
STATE = '目前，发行人董事会由两名董事组成，新任董事长尚未任命。'
CONDITION = '虽然发行人目前经营正常，但董事长、董事缺位如持续，可能产生管理风险。'
SUMMARY = EVENT + '目前，发行人董事长暂缺，若长期缺位可能影响管理。'
RULE = ('财务与业务重算后重写风险，量化余额及占比，保留仍成立的历史风险。\n'
        '历史沿革日期不滚动，期后变动单列。公司法任职/监事安排仍须当期核验。\n'
        '本期身份与正文一致；重大事项最后回写。')
REASON = 'historical_governance_risk_basis'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GovernanceRiskHistory(unittest.TestCase):
    def job(self, detail=EVENT+STATE+CONDITION, summary=None, rule=RULE, new_note=None,
            heading='（二）管理风险', end='2033-09-30', current_context=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        doc = Document()
        doc.add_heading('重大事项提示', 1)
        doc.add_heading('一、与发行人相关的重大事项', 2)
        if summary is not None:
            doc.add_paragraph(summary)
        doc.add_heading('第一节 风险提示及说明', 1)
        doc.add_heading(heading, 2)
        for line in current_context:
            doc.add_paragraph(line)
        doc.add_paragraph(detail)
        doc.add_heading('第二节 发行概况', 1)
        doc.add_paragraph(EVENT+STATE)
        doc.save(root/'old.docx')
        (root/'method.md').write_text(rule, encoding='utf-8')
        old = [dict(end='2033-06-30', scope='consolidated')]
        materials = [dict(path='old.docx', role='historical', sha256=digest(root/'old.docx'),
                          source_information=dict(issuer_name=ISSUER, relation='same_issuer', reporting_periods=old))]
        if new_note:
            note = Document()
            note.add_paragraph(ISSUER+'2033年1-9月财务报表附注')
            note.add_paragraph('一、公司基本情况')
            note.add_paragraph('公司名称：'+ISSUER)
            for line in new_note:
                note.add_paragraph(line)
            note.save(root/'notes.docx')
            materials.append(dict(path='notes.docx', role='notes', sha256=digest(root/'notes.docx')))
        data = dict(baseline_path='old.docx', baseline_sha256=materials[0]['sha256'], input_hash='7'*64,
                    source_reporting_periods=old, materials=materials,
                    knowledge=[dict(path='knowledge/method.md',local_path='method.md',sha256=digest(root/'method.md'))],
                    target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end=end,scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths = ob.prepare(root)
        plan = ob.load(root/paths['plan'])['operations']
        items = [g for g in ob.load(root/paths['ledger'])['obligations'] if g['reason']==REASON]
        return root, plan, items

    def test_existing_detail_and_same_event_in_summary_retain_dated_event_and_risk(self):
        root, plan, items = self.job(summary=SUMMARY)
        self.assertCountEqual([i['old'] for i in items],[EVENT+STATE+CONDITION,SUMMARY])
        word.apply_protected_edits(root/'old.docx',root/'marked.docx',root/'clean.docx','QA',plan)
        self.assertEqual(word.verify_protected_edits(root/'old.docx',root/'marked.docx',root/'clean.docx','QA',plan)['status'],'passed')
        self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])
        delivered = [p.text for p in Document(root/'clean.docx').paragraphs]
        for item in items:
            new = item['expected']
            self.assertIn(new,delivered)
            self.assertTrue(new.startswith(EVENT))
            self.assertNotIn('目前',new)
            self.assertIn('原募集说明书披露时',new)
            self.assertIn('如持续，可能产生管理风险' if item['old'].endswith(CONDITION) else '若长期缺位可能影响管理', new)
            self.assertTrue(any(ref.startswith('method.md#text/') for ref in item['evidence']))
        self.assertIn(EVENT+STATE,delivered)  # unrelated chapter
        self.assertFalse(any('2033年9月' in i['expected'] for i in items))

    def test_no_new_summary_or_forwarded_status_when_current_records_differ(self):
        for note in (None, ['2033年8月1日，公司股东任命郑航为发行人董事长。'],
                     ['截至2033年9月30日，发行人董事长为郑航。','截至2033年9月30日，发行人董事长空缺。']):
            with self.subTest(note=note):
                root, plan, items = self.job(new_note=note)
                self.assertEqual(len(items),1)
                self.assertEqual(items[0]['old'],EVENT+STATE+CONDITION)
                self.assertNotIn('目前',items[0]['expected'])
                self.assertNotIn('郑航',items[0]['expected'])
                self.assertTrue(all(op['kind']=='replace' for op in plan if op['obligation_id']==items[0]['id']))

    def test_independently_dated_historical_and_later_appointments_are_untouched(self):
        dated = '截至2033年6月30日，发行人董事长仍空缺。'
        new = '2033年8月1日，股东任命郑航为发行人董事长。'
        after = '目前，发行人董事长郑航已正式履职。'
        _, _, items = self.job(detail=EVENT+dated+STATE+new+after)
        self.assertEqual(len(items),1)
        self.assertTrue(items[0]['expected'].startswith(EVENT+dated))
        self.assertTrue(items[0]['expected'].endswith(new+after))
        for text in (EVENT+dated,EVENT+'截至2033年6月30日，发行人董事长目前仍空缺。',
                     EVENT+'原稿披露时，发行人董事长目前仍空缺。'):
            with self.subTest(text=text):
                self.assertEqual(self.job(detail=text)[2],[])

    def test_in_progress_appointment_keeps_its_original_procedural_status(self):
        state = '目前，发行人新任董事长仍在任命程序中，股东决定的效力不受影响。'
        _, _, items = self.job(detail=EVENT+state)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['expected'],EVENT+state.replace('目前','在原募集说明书披露时'))

    def test_ambiguous_events_or_unrelated_sections_do_not_trigger(self):
        unrelated = SUMMARY.replace('沈平','顾新')
        for options in (dict(detail=STATE+CONDITION), dict(detail=EVENT.replace('发行人','担保人')+STATE),
                        dict(detail=EVENT.replace('不再担任','拟不再担任')+STATE),
                        dict(detail=EVENT.replace('人事通知','假设情景')+STATE),
                        dict(detail=EVENT+STATE+'上述说法后来被否认。'),
                        dict(detail=EVENT+'目前，如发行人董事长空缺，将启动补选。'),
                        dict(detail=EVENT+STATE.replace('发行人','子公司')),
                        dict(detail=EVENT+STATE.replace('尚未任命','已经获任')),
                        dict(heading='（二）担保人治理风险'),dict(heading='（二）管理制度示例'),
                        dict(rule='风险与人员情况在业务部分核对。'), dict(end='2033-06-30'),
                        dict(current_context=('截至2033年6月30日的治理情况如下：',))):
            with self.subTest(options=options):
                self.assertEqual(self.job(**options)[2],[])
        for existing_summary in (unrelated,'本期投资项目的经营风险详见正文。'):
            _, _, items = self.job(summary=existing_summary)
            self.assertEqual([o['old'] for o in items],[EVENT+STATE+CONDITION])

    def test_forged_current_status_cannot_pass_writer_or_readback(self):
        root, plan, items = self.job()
        self.assertEqual(len(items),1)
        op = next(o for o in plan if o['obligation_id']==items[0]['id'])
        fake = copy.deepcopy(op)
        fake['new']=fake['field_binding']['new']=EVENT+'截至本期末，董事长仍然空缺。'
        with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
            word.apply_protected_edits(root/'old.docx',root/'forged-mark.docx',root/'forged.docx','QA',[fake])
        word.apply_protected_edits(root/'old.docx',root/'marked.docx',root/'clean.docx','QA',plan)
        tamper = Document(root/'clean.docx')
        next(p for p in tamper.paragraphs if p.text==op['new']).text=fake['new']
        tamper.save(root/'tampered.docx')
        self.assertFalse(ob.verify(root,root/'tampered.docx')['ok'])
