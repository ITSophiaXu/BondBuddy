import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import OUT, prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits


ISSUER = '合成明松建设有限公司'
SOURCE = '本募集说明书的财务数据来源于发行人2031年度经审计的财务报告及2032年1-6月未经审计的财务报告。'
HISTORY = '合成会计师事务所对发行人2031年度财务报表出具了编号为“合审甲号”的保留意见审计报告。2032年1-6月财务报告未经审计。'
RULE = '中期依据对应报表与附注。逐年度核对机构、报告号、意见、审计范围和基准。不推定中期已经审计。'
KIND = 'interim_financial_report_status'


class InterimReportStatus(unittest.TestCase):
    def job(self, notes=(), sheet_status='', historical_status='', note_owner=ISSUER,
            sheet_owner=ISSUER, existing='', rules=RULE, note_day='2032年1-9月',
            section='第五节 发行人主要财务情况', separate_report=(), extra_sheet=(), preamble=(), source=SOURCE,
            flow_scopes=('合并','合并'), flow_owner=None, before_source=(), balance_scope='合并'):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        base = Document()
        for line in (ISSUER, section, '一、财务报告编制及审计情况', '（一）审计情况', *before_source, source, HISTORY):
            base.add_paragraph(line)
        if existing:
            base.add_paragraph(existing)
        for line in ('（二）财务报表编制基础', '本公司遵守企业会计准则。', '第七节 增信情况',
                     '一、财务报告编制及审计情况', '（一）审计情况', SOURCE, HISTORY):
            base.add_paragraph(line)
        base.save(root/'draft.docx')
        wb = Workbook()
        sheet = wb.active
        sheet.title = balance_scope+'资产负债表'
        for row in ((sheet.title,),('编制单位：'+sheet_owner,'2032年9月30日','单位：元'),
                    *[(line,) for line in preamble],
                    ('本公司2032年1-9月财务报表'+sheet_status+'。' if sheet_status else '',),
                    ('项目','2032年9月末','2031年末'+historical_status),('资产总计',34560,29400)):
            sheet.append(row)
        for name,scope,label in zip(('利润表','现金流量表'),flow_scopes,('营业收入','经营活动产生的现金流量净额')):
            flow=wb.create_sheet(scope+name)
            for row in ((flow.title,),('编制单位：'+(flow_owner or sheet_owner),'2032年1-9月','单位：元'),
                        ('项目','2032年1-9月'),(label,12500)):
                flow.append(row)
        if extra_sheet:
            tab=wb.create_sheet('母公司资产负债表')
            for row in [('母公司资产负债表',),('编制单位：'+sheet_owner,'2032年9月末','单位：元'),
                        *[(line,) for line in extra_sheet],('项目','2032年9月末','2031年末'),('资产总计',200,190)]:
                tab.append(row)
        wb.save(root/'financial.xlsx')
        wb.close()
        doc = Document()
        for line in (note_owner+note_day+'财务报表附注','财务报表附注','二、财务报表的编制基础',*notes):
            doc.add_paragraph(line)
        doc.save(root/'interim.docx')
        (root/'rule.md').write_text(rules,encoding='utf-8')
        def digest(name):
            return hashlib.sha256((root/name).read_bytes()).hexdigest()
        def period(end):
            return dict(start='2032-01-01',end=end,period_kind='interim',scope='consolidated')
        original=period('2032-06-30')
        base_item=dict(role='historical',path='draft.docx',editing_baseline=True,sha256=digest('draft.docx'),
                       source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=[original]))
        data=dict(input_hash='c'*64,baseline_path='draft.docx',baseline_sha256=base_item['sha256'],
                  source_reporting_periods=[original],target=dict(issuer_name=ISSUER,
                  details=dict(target_reporting_periods=[period('2032-09-30')])),materials=[base_item,
                  dict(role='audit',path='financial.xlsx',sha256=digest('financial.xlsx')),
                  dict(role='audit',path='interim.docx',sha256=digest('interim.docx'))],
                  knowledge=[dict(local_path='rule.md',sha256=digest('rule.md'))])
        if separate_report:
            report=Document()
            for line in separate_report:
                report.add_paragraph(line)
            report.save(root/'report.docx')
            data['materials'].append(dict(role='audit',path='report.docx',sha256=digest('report.docx')))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        ledger=json.loads((root/paths['ledger']).read_bytes())
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        return root,[o for o in ledger['obligations'] if o['kind']==KIND],ops

    def test_closed_issuer_basis_replaces_only_the_signed_interim_in_place(self):
        annual = '本募集说明书中的财务数据来源于发行人2030年度、2031年度经审计的财务报告以及'
        original = annual + '2032年1-6月未经审计的财务报告。'
        root, items, ops = self.job(source=original)
        op, = [op for op in ops if op['location']=='docx/p/4' and op['kind']=='replace']
        self.assertEqual(op['old'],original)
        self.assertTrue(op['new'].startswith(annual+'2032年1-9月财务报表及同期财务报表附注。'))
        self.assertIn('审计状态待核实',op['new'])
        self.assertNotIn('未经审计',op['new'])
        self.assertEqual([o['id'] for o in items],[op['obligation_id']])
        self.assertFalse(any(o['location']=='docx/p/5' for o in ops))
        clean, marked = root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'draft.docx',marked,clean,'QA',ops)
        self.assertTrue(verify(root,clean)['ok'])
        text=[p.text for p in Document(clean).paragraphs]
        self.assertEqual(text[4:6],[op['new'],HISTORY])
        self.assertEqual(text.count(HISTORY),2)
        self.assertEqual(text.count(SOURCE),1)
        _,current_items,current_ops=self.job(source=op['new'])
        self.assertFalse(current_items)
        self.assertFalse(any(o['location'] in ('docx/p/4','docx/p/5') for o in current_ops))
        damaged=dict(op,new=op['new'].replace('年度经审计','年度未经审计'))
        damaged['field_binding']=dict(op['field_binding'],new=damaged['new'])
        with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
            apply_protected_edits(root/'draft.docx',marked,clean,'QA',[damaged])

    def test_unknown_audit_and_review_are_separate_and_reach_the_physical_location_and_summary(self):
        root,items,ops=self.job(notes=['本公司财务报表依企业会计准则编制。'])
        self.assertEqual(len(items),1)
        item=items[0]
        self.assertEqual(item['old'],SOURCE)
        self.assertIn('2032年1-9月',item['expected'])
        self.assertIn('财务报表及同期财务报表附注',item['expected'])
        for term in ('审计状态待核实','审阅状态待核实'):
            self.assertIn(term,item['expected'])
            self.assertIn(term,item['gap_summary'])
        for src in ('financial.xlsx#xlsx/','interim.docx#docx/','rule.md#','draft.docx#docx/'):
            self.assertTrue(any(ref.startswith(src) for ref in item['evidence']),src)
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'draft.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'draft.docx',marked,clean,'QA',ops)['status'],'passed')
        text=[p.text for p in Document(clean).paragraphs]
        self.assertEqual(text[4:6],[item['expected'],HISTORY])
        self.assertEqual(text.count(SOURCE),1)
        self.assertEqual(text.count(item['expected']),1)
        checked=verify(root,clean)
        self.assertTrue(checked['ok'],checked['issues'])
        row,=[r for r in checked['pending'] if r['id']==item['id']]
        self.assertEqual(row['disclosure'],item['gap_summary'])
        damaged=Document(clean)
        next(p for p in damaged.paragraphs if p.text==item['expected']).text='本期财务报表已经审计。'
        damaged.save(clean)
        self.assertFalse(verify(root,clean)['ok'])

    def test_current_proof_and_conflicts_are_specific_to_each_status(self):
        for lines,sheet,prior,expected,gaps in (
            (['本公司2032年1-9月财务报表未经审计。'],'','',('未经审计','审阅状态待核实'),('审阅状态待核实',)),
            (['本公司2032年1-9月财务报告已审阅。'],'','',('审计状态待核实','已审阅'),('审计状态待核实',)),
            (['本公司2032年1-9月财务报表未经审计，但已经审阅。'],'','',('未经审计','已审阅'),()),
            (['本公司2032年1-9月财务报表未经审阅。'],'经审计','',('已审计','未经审阅'),()),
            (['本公司2032年1-9月财务报告未经审计。'],'经审计','',('审计状态待核实','审阅状态待核实'),('审计状态待核实','审阅状态待核实')),
            (['本公司2032年1-6月财务报告已审计。','担保人2032年1-9月财务报告已审阅。',
              '本公司2032年1-9月财务报表拟进行审计。','本公司2032年1-9月备考财务报表已经审阅。',
              '本公司2032年1-9月财务报表已经委托合成会计师事务所审计。','本公司2032年9月财务报告已经审阅。'],
             '','（经审计）',('审计状态待核实','审阅状态待核实'),('审计状态待核实','审阅状态待核实')),
        ):
            with self.subTest(lines=lines,sheet=sheet):
                _,items,_=self.job(notes=lines,sheet_status=sheet,historical_status=prior)
                self.assertEqual(len(items),1)
                item=items[0]
                for phrase in expected:
                    self.assertIn(phrase,item['expected'])
                self.assertEqual(item['disclosed_gap'],bool(gaps))
                for phrase in ('审计状态待核实','审阅状态待核实'):
                    self.assertEqual(phrase in item.get('gap_summary',''),phrase in gaps)

    def test_ownership_period_knowledge_and_placement(self):
        for options in (dict(note_owner='合成北河投资有限公司'),dict(note_day='2032年1-6月'),dict(note_day='2032年9月')):
            _,items,_=self.job(notes=['本公司2032年1-9月财务报告已审计。'],**options)
            self.assertEqual(len(items),1)
            self.assertNotIn('财务报表附注',items[0]['expected'])
            self.assertIn('审计状态待核实',items[0]['expected'])
        for options in (dict(sheet_owner='合成北河投资有限公司'),dict(rules=''),dict(section='第七节 增信情况')):
            self.assertFalse(self.job(**options)[1])
        _,items,_=self.job()
        duplicate=items[0]['expected']
        _,again,ops=self.job(existing=duplicate)
        self.assertEqual(len(again),1)
        self.assertEqual(again[0]['printed_interim_source'][1],duplicate)
        self.assertTrue(any(op['kind']=='replace' and op['new'].endswith('下文所述的2032年1-9月财务资料。') for op in ops))

    def test_professional_report_binds_the_named_client_and_disclosed_engagement(self):
        for client,expected in ((ISSUER,'已审阅'),('发行人','审阅状态待核实'),('合成北河投资有限公司','审阅状态待核实')):
            with self.subTest(client=client):
                report=['独立审阅报告','我们审阅了'+client+'2032年1-9月财务报表。']
                _,items,_=self.job(separate_report=report)
                self.assertIn(expected,items[0]['expected'])
                self.assertIn('审计状态待核实',items[0]['gap_summary'])
                self.assertEqual(any(r.startswith('report.docx#') for r in items[0]['evidence']),client==ISSUER)
        notes=['本公司2032年1-9月财务报表未经审计、未经审阅。']
        _,items,_=self.job(notes=notes)
        _,again,_=self.job(notes=notes,existing=items[0]['expected'])
        self.assertEqual(again[0]['printed_interim_source'][1],items[0]['expected'])

    def test_partial_or_historical_lists_retain_their_own_dates_and_use_the_adjacent_disclosure(self):
        for source in (SOURCE.replace('本募集说明书','上期募集说明书'),SOURCE.replace('来源于','部分来源于'),
                       SOURCE.replace('。','，并参考其他资料。')):
            with self.subTest(source=source):
                root,items,ops=self.job(source=source)
                self.assertEqual([o['kind'] for o in ops if o['obligation_id']==items[0]['id']],['insert_after'])
                self.assertEqual(items[0]['old'],HISTORY)
                clean=root/'clean.docx'
                apply_protected_edits(root/'draft.docx',root/'marked.docx',clean,'QA',ops)
                self.assertTrue(verify(root,clean)['ok'])
                self.assertIn(source,[p.text for p in Document(clean).paragraphs])

    def test_plan_type_scope_and_printed_source_are_verified_against_the_frozen_documents(self):
        summary='发行人2032年1-9月财务数据取自发行人本期财务报表及同期财务报表附注。该期财务报表审计状态待核实，审阅状态待核实。'
        root,items,ops=self.job(existing=summary)
        clean=root/'clean.docx'
        apply_protected_edits(root/'draft.docx',root/'marked.docx',clean,'QA',ops)
        self.assertTrue(verify(root,clean)['ok'])
        self.assertEqual([p.text for p in Document(clean).paragraphs].count(summary),1)
        plan=root/OUT/'plan.json'
        original=plan.read_bytes()
        for change in (dict(kind='insert_after'),dict(evidence=[]),dict(location='docx/p/5')):
            with self.subTest(change=change):
                tampered=json.loads(original)
                next(op for op in tampered['operations'] if op['obligation_id']==items[0]['id']).update(change)
                plan.write_text(json.dumps(tampered),encoding='utf-8')
                self.assertFalse(verify(root,clean)['ok'])
        plan.write_bytes(original)
        for pos,wrong in ((4,SOURCE),(6,'本期财务资料已审计。')):
            doc=Document(clean)
            doc.paragraphs[pos].text=wrong
            doc.save(root/'damaged.docx')
            self.assertFalse(verify(root,root/'damaged.docx')['ok'])

    def test_partial_or_mixed_statement_sets_only_identify_the_supported_sheets(self):
        for options,supported in (
                (dict(flow_scopes=()),'合并资产负债表'),
                (dict(flow_scopes=('母公司','母公司')),'合并资产负债表'),
                (dict(flow_owner='合成其他乙有限公司'),'合并资产负债表'),
                (dict(balance_scope='母公司',flow_scopes=('母公司','母公司')),'母公司资产负债表')):
            with self.subTest(options=options):
                _,items,ops=self.job(**options)
                self.assertFalse(any(o['kind']=='replace' and o['location']=='docx/p/4' for o in ops))
                self.assertIn(supported,items[0]['expected'])
                self.assertNotIn('财务数据取自发行人本期财务报表',items[0]['expected'])

    def test_local_alias_controls_issuer_wide_claims(self):
        foreign='本小节中的“本公司”专指担保人合成其他乙有限公司。'
        _,items,_=self.job(source=SOURCE.replace('来源于发行人','来源于本公司'),before_source=(foreign,))
        self.assertFalse(items)
        _,items,_=self.job(source=SOURCE,before_source=(foreign,))
        self.assertEqual(items[0]['reason'],'closed_interim_report_source')

    def test_ineffective_or_prohibited_source_rule_cannot_authorize_an_issuer_wide_claim(self):
        for rule in ('本项目明确禁止依据“中期依据对应报表与附注”更新财务数据来源总括句。',
                     '旧规则“中期依据对应报表与附注”已经废止。','示例：中期依据对应报表与附注。',
                     RULE+'本项目明确禁止更新财务数据来源总括句。'):
            with self.subTest(rule=rule):
                self.assertFalse(self.job(rules=rule)[1])

    def test_local_declarations_override_an_issuers_cover(self):
        stated='报告主体：合成其他乙有限公司'
        for notes in ([stated,'本公司本期财务报表已审计。'],
                      ['（一）合成其他乙有限公司','本公司2032年1-9月财务报告已审计。'],
                      ['（二）担保人财务资料','本公司本期财务报表已审计。'],
                      ['本节所称本期指2031年1-9月。','本期财务报表已审计。'],
                      ['以下采用母公司单体口径。','本期财务报表已审计。']):
            with self.subTest(notes=notes):
                _,items,_=self.job(notes=notes)
                self.assertIn('审计状态待核实',items[0]['gap_summary'])
        _,items,_=self.job(notes=[stated,'报告主体：'+ISSUER,'本公司本期财务报表已审计。'])
        self.assertIn('已审计',items[0]['expected'])
        self.assertIn('interim.docx#docx/p/4',items[0]['evidence'])
        _,items,_=self.job(separate_report=['独立审阅报告','我们审计了'+ISSUER+'2032年1-9月财务报表。'])
        self.assertIn('审计状态待核实',items[0]['gap_summary'])
        _,items,_=self.job(separate_report=['独立审阅报告','附件：审阅报告示范格式','我们审阅了'+ISSUER+'2032年1-9月财务报表。'])
        self.assertIn('审阅状态待核实',items[0]['gap_summary'])
        _,items,_=self.job(extra_sheet=['本公司本期财务报表已审计。'])
        self.assertIn('审计状态待核实',items[0]['gap_summary'])
        self.assertIn('母公司',items[0]['expected'])
        _,items,_=self.job(preamble=['本栏“本期”指2031年1-9月。','本公司本期财务报表已审计。'])
        self.assertIn('审计状态待核实',items[0]['gap_summary'])


if __name__=='__main__':
    unittest.main()
