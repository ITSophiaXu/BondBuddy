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
            heading='（二）管理风险', end='2033-09-30', current_context=(), note_owner=ISSUER):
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
            note.add_paragraph(note_owner+'2033年1-9月财务报表附注')
            note.add_paragraph('一、公司基本情况')
            note.add_paragraph('公司名称：'+note_owner)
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

    def test_current_appointment_and_incumbency_keep_their_own_dates_and_sources(self):
        appointment='2033年8月1日，公司股东任命郑航为发行人董事长。'
        incumbent='截至2033年9月30日，发行人董事长为郑航。'
        vacant='截至2033年9月30日，发行人董事长空缺。'
        for note in (None,[appointment],[incumbent],[appointment,incumbent],[incumbent,vacant]):
            with self.subTest(note=note):
                root, plan, items = self.job(new_note=note)
                self.assertEqual(len(items),1)
                self.assertEqual(items[0]['old'],EVENT+STATE+CONDITION)
                self.assertNotIn('目前',items[0]['expected'])
                disclosure=items[0]['expected']
                self.assertTrue(disclosure.startswith(EVENT))
                for original in note or ():
                    self.assertIn(original,disclosure)
                self.assertEqual('2033年9月30日' in disclosure,incumbent in (note or ()))
                self.assertEqual('财务报表附注' in disclosure,bool(note))
                self.assertEqual('待核实' in disclosure,note==[incumbent,vacant])
                self.assertEqual(bool(items[0]['disclosed_gap']),note==[incumbent,vacant])
                for index in range(len(note or ())):
                    self.assertIn(f'notes.docx#docx/p/{3+index}',items[0]['evidence'])
                self.assertTrue(all(op['kind']=='replace' for op in plan if op['obligation_id']==items[0]['id']))
                if note==[incumbent,vacant]:
                    word.apply_protected_edits(root/'old.docx',root/'marked.docx',root/'clean.docx','QA',plan)
                    checked=ob.verify(root,root/'clean.docx')
                    self.assertTrue(checked['ok'],checked['issues'])
                    self.assertIn(items[0]['gap_summary'],[p.get('disclosure') for p in checked['pending']])

    def test_current_records_require_same_owner_role_finality_and_date(self):
        rejected=('2033年8月1日，公司股东拟任命郑航为发行人董事长。',
                  '2033年8月1日，公司股东未任命郑航为发行人董事长。',
                  '若2033年8月1日，公司股东任命郑航为发行人董事长。',
                  '2033年8月1日，公司股东任命郑航为子公司董事长。',
                  '2033年8月1日，公司股东任命郑航为控股股东董事长。',
                  '2033年8月1日，公司股东任命郑航为发行人副董事长。',
                  '2033年6月1日，公司股东任命郑航为发行人董事长。',
                  '2033年10月1日，公司股东任命郑航为发行人董事长。',
                  '截至2033年8月31日，发行人董事长为郑航。',
                  '截至2033年9月30日，发行人董事长为候选人。')
        _,_,items=self.job(new_note=rejected)
        self.assertNotIn('财务报表附注',items[0]['expected'])
        _,_,items=self.job(new_note=('2033年8月1日，公司股东任命郑航为发行人董事长。','上述任命已被撤销。'))
        self.assertNotIn('任命郑航',items[0]['expected'])
        for options in (dict(note_owner='合成医疗有限公司',new_note=('截至2033年9月30日，本公司董事长为郑航。',)),
                        dict(new_note=('二、子公司基本情况','截至2033年9月30日，本公司董事长为郑航。'))):
            with self.subTest(options=options):
                _,_,items=self.job(**options)
                self.assertNotIn('财务报表附注',items[0]['expected'])
        old='截至2033年6月30日，发行人董事长仍空缺。'
        now='截至2033年9月30日，发行人董事长为郑航。'
        _,_,items=self.job(detail=EVENT+old,new_note=(now,))
        self.assertEqual(len(items),1)
        self.assertIn(EVENT+old,items[0]['expected'])
        self.assertIn(now,items[0]['expected'])
        arrival='2033年8月1日，公司股东任命郑航为发行人董事长。'
        account='截至2033年9月30日，郑航担任发行人董事长。'
        _,_,items=self.job(new_note=(arrival+account,))
        self.assertIn(arrival+account,items[0]['expected'])
        self.assertIn('notes.docx#docx/p/3',items[0]['evidence'])

    def test_same_mandate_prohibition_vetoes_only_that_directive(self):
        options=(('原有“保留仍成立的历史风险”规定已废止。',0),
                 ('禁止按“任职/监事安排仍须当期核验”处理。',0),
                 ('“重大事项最后回写”规则已废止。',1),
                 ('无须复核土地出让规则，保留仍成立的历史风险。',2),
                 ('原有“保留旧担保条款”规定已废止。',2))
        for change,count in options:
            with self.subTest(change=change):
                _,_,items=self.job(summary=SUMMARY,rule=RULE+'\n'+change)
                self.assertEqual(len(items),count)

    def test_explicit_governance_action_ban_and_repeal_of_the_old_directive(self):
        prohibition='本期不得对历史治理披露作时点改写'
        repeal='保留仍成立的历史风险的旧规则已废止'
        for rule,count in ((prohibition+'；'+repeal+'。',0),(prohibition+'。',0),(repeal+'。',0),
                           ('本期禁止对历史治理风险披露进行时点调整。',0),
                           ('本期不得对历史土地披露作时点改写；保留仍成立的历史担保条款的旧规则已废止。',1),
                           ('不得把历史治理风险误认作本期已发生风险。',1),
                           ('本期不禁止对历史治理披露作时点改写。',1)):
            with self.subTest(rule=rule):
                self.assertEqual(len(self.job(rule=RULE+'\n'+rule)[2]),count)

    def test_incumbent_before_the_office_and_named_issuer(self):
        for owner in ('发行人',ISSUER):
            with self.subTest(owner=owner):
                fact='截至2033年9月30日，'+owner+'现任董事长为郑航。'
                _,_,items=self.job(new_note=[fact])
                self.assertIn(fact,items[0]['expected'])
                self.assertIn('notes.docx#docx/p/3',items[0]['evidence'])

    def test_withdrawal_survives_neutral_prose_and_respects_the_intervening_owner(self):
        appoint='2033年8月1日，公司股东任命郑航为发行人董事长。'
        neutral='会议按章程召开。'
        retract='上述任命已被撤销。'
        for evidence in ([appoint,neutral,retract],[appoint+neutral+retract]):
            _,_,items=self.job(new_note=evidence)
            self.assertNotIn(appoint,items[0]['expected'])
        other='2033年8月3日，公司股东任命温晴为子公司董事长。'
        _,_,items=self.job(new_note=[appoint,other,neutral,retract])
        self.assertIn(appoint,items[0]['expected'])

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
        condition='虽然发行人目前公司治理机制正常运作，但在董事长、董事缺位问题上如长期无法解决，可能造成管理风险。'
        _,_,items=self.job(detail=EVENT+state+condition)
        self.assertEqual(items[0]['expected'],EVENT+(state+condition).replace('目前','在原募集说明书披露时'))

    def test_departure_does_not_time_qualify_another_officer_or_unrelated_clause(self):
        examples = (
            '目前，发行人副董事长尚未任命。',
            '发行人目前统一使用新商标，公司章程规定董事长空缺时由副董事长代行职权。',
            '目前，发行人章程规定，董事长缺位时由副董事长代行职权。',
            '发行人董事长尚未任命，公司目前统一使用新商标。',
        )
        for description in examples:
            with self.subTest(description=description):
                self.assertEqual(self.job(detail=EVENT+description)[2], [])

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
