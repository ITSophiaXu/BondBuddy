import hashlib
import json
from datetime import date as calendar_date
from pathlib import Path
import shutil
import tempfile
import unittest

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring import direct_obligations as ob
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits


ISSUER = '合成沅松能源有限公司'
OLD = '报告期内，公司未发生会计估计变更。'
POLICY = '本集团本期未发生会计政策变更。'
ESTIMATE = '本公司本期无会计估计变更。'
RULE = '中期依据对应报表与附注。保留相互冲突的值、版本、时点和来源。'


def write_document(path, lines):
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    doc.save(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class AccountingDisclosures(unittest.TestCase):
    def job(self, policy=(POLICY,), estimate=(ESTIMATE,), owner=ISSUER, date='2036年1-9月',
            old_policy=OLD, old_estimate=OLD, source_header='四、会计政策、会计估计的变更',
            target_header='第五章 发行人主要财务情况', rules=RULE, note_preamble=(), extra_target=(),
            target_scope=(), note_end=(),dates=('2036-06-30','2036-09-30'),baseline=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        write_document(root/'base.docx', [ISSUER, '第三章 发行人治理', '董事会决定会计政策及会计估计变更方案。',
                       target_header, *target_scope, '（三）重要会计政策和会计估计变更', '1.重要会计政策变更', old_policy,
                       '2.重要会计估计变更', old_estimate, *extra_target, '第八章 增信情况',
                       '（三）重要会计政策和会计估计变更', '1.重要会计政策变更', OLD])
        if baseline:
            shutil.copyfile(baseline, root/'base.docx')
        write_document(root/'notes.docx', [owner+date+'财务报表附注', *note_preamble, source_header,
                       '（一）会计政策的变更', *policy, '（二）会计估计变更', *estimate, *note_end])
        book = Workbook()
        sheet = book.active
        sheet.title = '合并资产负债表'
        end=calendar_date.fromisoformat(dates[1])
        closing=f'{end.year}年{end.month}月末'
        for row in [('合并资产负债表',),('编制单位：'+ISSUER,closing,'单位：元'),
                    ('项目',closing,'2035年末'),('资产总计',16020,14670)]:
            sheet.append(row)
        book.save(root/'book.xlsx')
        book.close()
        (root/'rule.md').write_text(rules,encoding='utf-8')
        def period(end):
            return dict(start='2036-01-01',end=end,period_kind='interim',scope='consolidated')
        before, after = map(period,dates)
        original = dict(path='base.docx',role='historical',editing_baseline=True,sha256=digest(root/'base.docx'),
                        source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=[before]))
        data = dict(input_hash='5'*64,baseline_path='base.docx',baseline_sha256=original['sha256'],
                    source_reporting_periods=[before],target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[after])),
                    materials=[original,*[dict(path=name,role='audit',sha256=digest(root/name)) for name in ('notes.docx','book.xlsx')]],
                    knowledge=[dict(local_path='rule.md',sha256=digest(root/'rule.md'))])
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths = ob.prepare(root)
        ops = json.loads((root/paths['plan']).read_bytes())['operations']
        items = [o for o in json.loads((root/paths['ledger']).read_bytes())['obligations']
                 if o['kind']=='accounting_change_declaration']
        return root,items,ops

    def physical(self, job, all_unchanged=False):
        root,items,ops=job
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        coverage=ob.verify(root,clean)
        if all_unchanged:
            self.assertEqual(ops,[])
            self.assertEqual(coverage['issues'],[{'code':'no_verified_current_period_edits'}])
        else:
            self.assertTrue(coverage['ok'],coverage['issues'])
        note={p['id']:p.get('disclosure','') for p in coverage['pending']}
        lines=[p.text for p in Document(clean).paragraphs]
        item=next((i for i in items if i['row_label']=='会计政策'),None)
        return clean,lines[lines.index('1.重要会计政策变更')+1],note.get(item['id'],'') if item else '',ops

    def test_details_require_a_contiguous_current_issuer_declaration(self):
        detail=('变更内容为将仓储服务履约进度按产出法计量。','生效日期为2036年2月1日。',
                '对期初未分配利润的影响为增加88万元。')
        for switch in ('以下系合成杉枝控股有限公司的处理情况。','附注另列上年度采用的处理方法如下。'):
            with self.subTest(switch=switch):
                _,body,summary,_=self.physical(self.job(policy=('本集团本期发生会计政策变更。',switch,*detail)))
                for text in (body,summary):
                    self.assertIn('本期',text.replace('2036年1-9月','本期'))
                    self.assertIn('发生会计政策变更',text)
                    self.assertNotIn('产出法',text)
                    self.assertNotIn('88万元',text)
                    self.assertNotIn('2月1日',text)
                    self.assertIn('待核',text)

    def test_nonfacts_and_impossible_dates_cannot_discharge_a_detail(self):
        for day in ('尚待确定','2036年2月31日','2040年1月1日'):
            with self.subTest(day=day):
                _,body,summary,_=self.physical(self.job(policy=('本集团本期发生会计政策变更。','具体内容为待核实。',
                    f'执行日期为{day}。','对期初未分配利润的影响为暂无可用测算。')))
                for text in (body,summary):
                    self.assertIn('具体内容、适用日期、影响待核实',text)
                    self.assertNotIn('暂无可用测算',text)
                    self.assertNotIn('执行日期为',text)

    def test_earlier_positive_ytd_and_later_negative_ytd_use_both_dates_in_word_and_summary(self):
        first=self.job(policy=('本集团本期发生会计政策变更。',),date='2036年1-6月',dates=('2036-03-31','2036-06-30'))
        previous,_,old_gap,_=self.physical(first)
        self.assertIn('具体内容',old_gap)
        _,body,summary,_=self.physical(self.job(baseline=previous))
        for text in (body,summary):
            self.assertIn('2036年1-6月',text)
            self.assertIn('2036年1-9月',text)
            self.assertIn('发生会计政策变更',text)
            self.assertIn('未发生会计政策变更',text)
            self.assertRegex(text,'冲突|不一致')
            self.assertIn('具体内容',text)
            self.assertIn('待核',text)

    def test_same_target_dated_claim_is_checked_even_if_file_metadata_is_older(self):
        previous='据财务报表附注，2036年1-9月发行人未发生会计政策变更。'
        _,body,summary,_=self.physical(self.job(old_policy=previous,policy=('本集团本期发生会计政策变更。',)))
        for text in (body,summary):
            self.assertIn('未发生会计政策变更',text)
            self.assertIn('发行人发生会计政策变更',text)
            self.assertRegex(text,'冲突|不一致')
            self.assertIn('待核',text)
        _,body,_,ops=self.physical(self.job(old_policy=previous))
        self.assertEqual(body,previous)
        self.assertFalse(any(o['old']==previous for o in ops))

    def test_scoped_policy_and_estimate_replace_duplicate_source_line_and_survive_word_projections(self):
        root,items,ops = self.job()
        self.assertEqual(len(items),2)
        clean, marked = root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        lines=[p.text for p in Document(clean).paragraphs]
        policy, estimate=lines[lines.index('1.重要会计政策变更')+1],lines[lines.index('2.重要会计估计变更')+1]
        self.assertRegex(policy,r'2036年1-9月.*(?:未发生|无)会计政策变更')
        self.assertNotIn('会计估计', policy)
        self.assertRegex(estimate,r'2036年1-9月.*(?:未发生|无)会计估计变更')
        self.assertIn(OLD,estimate)
        self.assertEqual(lines[-1],OLD)
        self.assertIn('董事会决定会计政策及会计估计变更方案。',lines)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        self.assertTrue(ob.verify(root,clean)['ok'])
        for item in items:
            for source in ('base.docx#','notes.docx#','book.xlsx#','rule.md#'):
                self.assertTrue(any(r.startswith(source) for r in item['evidence']))
        doc=Document(clean)
        next(p for p in doc.paragraphs if p.text==policy).text=estimate
        doc.save(clean)
        self.assertFalse(ob.verify(root,clean)['ok'])

    def test_affirmative_and_negative_sources_remain_distinct(self):
        _,items,_=self.job(policy=('本集团本期发生会计政策变更。',))
        p,e=items
        self.assertIn('发生会计政策变更',p['expected'])
        self.assertIn('待核',p['gap_summary'])
        self.assertNotIn('发生会计政策变更',e['expected'])

    def test_explicit_positive_with_published_details_keeps_the_detail_in_the_policy_column(self):
        statement='本集团本期发生会计政策变更，变更内容为将仓储服务履约进度按产出法计量。'
        _,items,_=self.job(policy=(statement,'执行日期为2036年3月1日。','对期初未分配利润的影响为减少22万元。'))
        self.assertIn('发生会计政策变更',items[0]['expected'])
        for phrase in ('按产出法计量','2036年3月1日','减少22万元'):
            self.assertIn(phrase,items[0]['expected'])
        self.assertFalse(items[0]['disclosed_gap'])

    def test_keeps_neighboring_substantive_text_while_qualifying_a_prior_estimate_declaration(self):
        separate='前一年度坏账准备的计算基数见历史报表。'
        root,items,ops=self.job(extra_target=(separate,))
        self.assertEqual(len(items),2)
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        self.assertIn(separate,[p.text for p in Document(root/'clean.docx').paragraphs])

    def test_sample_appendix_cannot_reopen_the_official_note_section(self):
        _,items,_=self.job(note_preamble=('一、公司基本情况','本公司正常经营。','附录：仅供参考的示例',))
        self.assertEqual(items,[])

    def test_missing_policy_evidence_does_not_inherit_the_estimate_statement(self):
        _,items,_=self.job(policy=('执行会计准则的一般要求。',))
        p,e=items
        self.assertTrue(p['disclosed_gap'])
        self.assertIn('会计政策',p['gap_summary'])
        self.assertNotIn('未发生会计政策变更',p['expected'])
        self.assertFalse(e['disclosed_gap'])

    def test_withdrawn_hypothetical_and_conflicting_statements_do_not_certify_absence(self):
        for lines in ((POLICY, '上述政策变更表述已撤回。'),
                      (POLICY, '前述说明仅适用于担保人。'),
                      ('示例：'+POLICY,), (POLICY,'本集团本期发生会计政策变更。'),
                      ('本集团上期未发生会计政策变更。',), ('担保人本期未发生会计政策变更。',)):
            with self.subTest(lines=lines):
                _,items,_=self.job(policy=lines)
                self.assertTrue(items[0]['disclosed_gap'])
                self.assertNotIn('本期未发生会计政策变更',items[0]['expected'])

    def test_later_named_correction_and_an_independent_party_remain_with_their_own_field(self):
        _,items,_=self.job(estimate=(ESTIMATE,'前述关于本公司会计政策的说明已经撤回。'))
        self.assertTrue(items[0]['disclosed_gap'])
        self.assertFalse(items[1]['disclosed_gap'])
        _,items,_=self.job(policy=(POLICY,'担保人撤回其会计政策变更决议。'))
        self.assertFalse(items[0]['disclosed_gap'])
        _,items,_=self.job(note_end=('六、补充说明','前述关于本公司会计政策的说明已经撤回。'))
        self.assertTrue(items[0]['disclosed_gap'])
        self.assertFalse(items[1]['disclosed_gap'])

    def test_other_entity_period_example_section_and_absent_rule_do_not_authorize_an_edit(self):
        for opts in ({'owner':'合成异主体有限公司'}, {'date':'2036年1-3月'}, {'source_header':'四、担保人的会计政策、会计估计变更'},
                     {'target_header':'第五章 担保人财务情况'},{'rules':'无对应编制依据。'},
                     {'target_scope':('二、担保人的财务资料',)},
                     {'rules':'已废止：中期依据对应报表与附注。'},
                     {'note_preamble':('本附注为示例。',)}):
            with self.subTest(opts=opts):
                _,items,_=self.job(**opts)
                self.assertEqual(items,[])

    def test_writer_rebuilds_source_authority_when_a_policy_result_is_tampered(self):
        root,items,ops=self.job()
        op=next(o for o in ops if o['obligation_id']==items[0]['id'])
        op['new']='发行人本期发生了会计政策变更。'
        op['field_binding']['new']=op['new']
        with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
            apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)

    def test_previously_delivered_dated_field_rolls_forward_without_relabeling_its_history(self):
        earlier='据财务报表附注，2036年1-6月发行人未发生会计政策变更。'
        root,items,ops=self.job(old_policy=earlier,policy=('本集团本期发生会计政策变更。',))
        p=next(i for i in items if i['row_label']=='会计政策')
        self.assertIn(earlier,p['expected'])
        self.assertIn('2036年1-9月发行人发生会计政策变更',p['expected'])
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        repeat=self.job(baseline=root/'clean.docx',policy=('本集团本期发生会计政策变更。',),estimate=('本集团本期发生会计估计变更。',))
        _,body,summary,repeated_ops=self.physical(repeat)
        self.assertEqual(body,p['expected'])
        self.assertFalse(any(o['old']==body for o in repeated_ops))
        self.assertIn('具体内容、适用日期、影响待核实',summary)
        self.assertNotIn('冲突',body+summary)

    def test_explicit_reattribution_allows_only_the_current_subjects_supported_details(self):
        elsewhere='以下系合成杉枝控股有限公司的处理情况。'
        _,body,summary,_=self.physical(self.job(policy=('本集团本期发生会计政策变更。',elsewhere,
            '实际影响为减少555万元。',ISSUER+'本期发生会计政策变更。','具体内容为将仓储服务履约进度按产出法计量。',
            '执行日期为尚待确定。','对期初未分配利润的影响为增加12万元。')))
        for text in (body,summary):
            self.assertIn('产出法',text)
            self.assertIn('增加12万元',text)
            self.assertIn('适用日期待核实',text)
            self.assertNotIn('555万元',text)

    def test_repeated_conflict_and_richer_current_material_preserve_the_physical_chain(self):
        old='据财务报表附注，2036年1-9月发行人未发生会计政策变更。'
        changed=('本集团本期发生会计政策变更。','变更内容为将仓储服务履约进度按产出法计量。')
        previous,_,_,_=self.physical(self.job(old_policy=old,policy=changed))
        frozen,body,summary,ops=self.physical(self.job(baseline=previous,policy=changed),all_unchanged=True)
        self.assertFalse(any(o['old']==body for o in ops))
        for text in (body,summary):
            self.assertIn('冲突',text)
            self.assertIn('未发生会计政策变更',text)
            self.assertIn('发行人发生会计政策变更',text)
            self.assertIn('适用日期、影响待核实',text)
        full=(*changed,'执行日期为2036年2月1日。','对期初未分配利润的影响为减少22万元。')
        _,richer,remaining,_=self.physical(self.job(baseline=frozen,policy=full))
        self.assertIn(body,richer)
        for text in (richer,remaining):
            self.assertIn('减少22万元',text)
            self.assertIn('冲突',text)

    def test_implicit_subject_and_forecast_do_not_displace_current_issuer_within_printed_paragraph(self):
        switch='以下系合成杉枝控股有限公司的处理情况。'
        source=('发行人本期发生会计政策变更。'+switch+'本期发生会计政策变更。对期初未分配利润的影响为增加555万元。',
                ISSUER+'本期发生会计政策变更。预计执行日期为待定。对期初未分配利润的影响为减少23万元。')
        _,body,summary,_=self.physical(self.job(policy=source))
        for text in (body,summary):
            self.assertNotIn('555万元',text)
            self.assertIn('减少23万元',text)
            self.assertIn('具体内容、适用日期待核实',text)

    def test_same_target_differing_amounts_survive_as_an_explicit_unresolved_disclosure(self):
        common=('发行人本期发生会计政策变更。','具体内容为将服务收入按履约进度确认。','生效日期为2036年2月1日。')
        old=('对期初未分配利润的影响为减少22万元。',)
        new=('对期初未分配利润的影响为减少35万元。',)
        first,_,_,_=self.physical(self.job(policy=common+old))
        second,body,summary,_=self.physical(self.job(baseline=first,policy=common+new))
        for text in (body,summary):
            self.assertIn('减少22万元',text)
            self.assertIn('减少35万元',text)
            self.assertIn('待核',text)
        _,body2,summary2,_=self.physical(self.job(baseline=second,policy=common+new),all_unchanged=True)
        self.assertEqual(body2,body)
        self.assertEqual(summary2,summary)
