import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER,grid


class OutstandingBonds(unittest.TestCase):
    def run_case(self,mode='ok',history=None,issue=None,closing_definition=None):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root=Path(work.name)
        d=Document()
        d.add_paragraph(ISSUER)
        d.add_paragraph('本募集说明书的财务数据均为合并口径。')
        grid(d,[['发行人/本公司/合成山湖','指',ISSUER]])
        if issue is not None:
            d.add_paragraph(issue.get('section','三、前次公司债券募集资金使用情况'))
            for line in issue.get('before',()):
                d.add_paragraph(line)
            d.add_paragraph(issue.get('claim','发行人于2031年2月2日发行'+ISSUER+
                                      '2031年非公开发行公司债券（第一期），发行规模为15.00万元。'))
            d.add_paragraph('表1-1 发行人已发行公司债券情况')
            d.add_paragraph('单位：万元、%')
            issue_rows=[['合成甲债','合成山湖','2031/2/2-2036/2/2','15.00','2.50','尚未到期']]
            if issue.get('ambiguous'):
                issue_rows.append(['同年另一券','合成山湖','2031/6/1-2034/6/1','5.00','3.01','尚未到期'])
            grid(d,[['债券名称','发行人','债券期限','发行规模','票面利率/回售调整后利率','截至本募集说明书签署日偿还情况'],*issue_rows])
        if history is not None:
            grid(d,[['合成下属','指','合成下属产业有限公司']])
            if history.get('ambiguous_alias'):
                grid(d,[['合成下属','指',ISSUER]])
            d.add_paragraph('表1-2 发行人及其子公司已发行债务融资工具情况')
            d.add_paragraph('单位：万元、%')
            grid(d,[['债券名称','发行人','债券期限','发行规模','票面利率/回售调整后利率','截至本募集说明书签署日偿还情况'],
                    [history.get('name','合成甲债'),history.get('issuer','合成下属'),
                     history.get('term','2031/2/1-2036/2/1'),history.get('size','15.00'),
                     history.get('rate','2.50'),'尚未到期']])
        d.add_paragraph('表2-1 发行人合并资产负债表')
        d.add_paragraph('单位：万元')
        grid(d,[['项目','2034年4月末','2033年末'],['应付债券','15.00','15.00'],['一年内到期的非流动负债','8.00','7.00']])
        current=mode in ('current_wrong','existing_gap','current_without_reconciled_note','current_unknown_issuer')
        if history is not None:
            d.add_paragraph('发行人存续债券情况如下。')
        d.add_paragraph('表2-2 截至'+('2034年8月末' if current else '2034年4月末')+'发行人存续债券情况')
        d.add_paragraph('单位：万元')
        term=('2031/2/1-2036/2/1（发行期限与本期附注所列日期不同，待核）' if mode=='resolved_term'
              else '2031/2/1-2036/2/2')
        if history is not None:
            term=history.get('primary_term','2031/2/2-2036/2/1')
        first='本期未核实（原2034-08-31列示15.00）' if mode=='existing_gap' else '15.00'
        grid(d,[['债券名称','发行人','发行期限','发行规模','发行利率','债券净额'],
                ['合成甲债',history.get('primary_issuer','合成山湖') if history is not None else '合成山湖',term,'15.00','2.50',first],
                ['合成乙债','第三方' if mode in ('unknown_issuer','current_unknown_issuer') else '合成山湖','2032/1/1-2035/1/1','5.00','3.15','5.01' if current else '5.00'],
                ['合计','','','20.00','','20.02' if current else '20.00']])
        note=Document()
        note.add_paragraph(ISSUER+'2034年1-8月财务报表附注')
        note.add_paragraph('五、合并财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币元。')
        if closing_definition:
            note.add_paragraph(f'“期末”指{closing_definition}。')
        note.add_paragraph('（一）一年内到期的非流动负债')
        grid(note,[['项目','期末余额','年初余额'],['一年内到期的应付债券','50100','50000'],
                   ['应付利息','29900','20000'],['合计','80000','999999' if mode=='bad_opening_due' else '70000']])
        note.add_paragraph('（二）应付债券')
        note.add_paragraph('应付债券的增减变动')
        grid(note,[['债券名称','面值','发行日期','债券期限','发行金额','年初余额（含一年内到期）'],
                   ['合成甲债','150000','2037-1-1' if mode=='future_issue' else '2031-2-1','2031/2/1-2036/2/1','150000','150000'],
                   ['合成乙债','50000','2032-1-1','2032/1/1-2035/1/1','50000','50000'],
                   ['合计','200000','—','—','200000','200000']])
        head=['债券名称','本期发行','溢折价摊销','本期偿还','一年内到期非流动负债','期末余额']
        note.add_paragraph('接上表：（续）')
        grid(note,[head,['合成甲债','','100','','','150101' if mode=='shift' else '150100']])
        note.add_paragraph('接上表：（续）')
        grid(note,[head,['合成乙债','','100','','50100',''],['合计','','200','','50100',
                   '199999' if mode=='current_without_reconciled_note' else '150100']])
        wb=Workbook()
        if issue and issue.get('security'):
            for doc in (d,note):
                for t in doc.tables:
                    for row in t.rows:
                        if row.cells[0].text=='合成甲债':
                            row.cells[0].text=issue['security']
        s=wb.active;s.title='合并资产负债表'
        for r in [[s.title],['编制单位：'+ISSUER,'2034年8月末','单位：元'],['项目','期末余额','年初余额'],
                  ['应付债券','150100','150000'],['一年内到期的非流动负债','80000','70000']]:
            s.append(r)
        mats=[]
        for name,role,obj in [('origin.docx','historical',d),('note.docx','notes',note),('actual.xlsx','financial',wb)]:
            p=root/name;obj.save(p)
            mats.append(dict(path=name,role=role,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        before=[dict(end='2034-04-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='d'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end='2034-08-31',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        clean=root/'clean.docx'
        apply_protected_edits(root/'origin.docx',root/'marked.docx',clean,'Synthetic QA',ops)
        result=verify(root,clean)
        self.assertTrue(result['ok'],result['issues'])
        return root,Document(clean)

    def test_contract_dates_show_both_sources_and_identified_balances_in_user_summary(self):
        root,document=self.run_case()
        records=[item.get('disclosure') for item in verify(root,root/'clean.docx')['pending']
                 if item.get('reason')=='outstanding_security_terms']
        self.assertEqual(len(records),1)
        self.assertIn(records[0],[p.text for p in document.paragraphs])
        for token in ('合成甲债','2031/2/1-2036/2/2','2031-02-01','2036-02-01','合成乙债',
                      '15.01万元','5.01万元','20.02万元','发行文件'):
            self.assertIn(token,records[0])

    def test_outstanding_security_issuer_conflict_is_local_and_in_verified_summary(self):
        root,document=self.run_case(history={})
        paragraphs=[p.text for p in document.paragraphs]
        text=next((s for s in paragraphs if '发行主体' in s and '待核实' in s),'')
        for token in ('合成甲债',ISSUER,'合成下属产业有限公司','表1-2','表2-2'):
            self.assertIn(token,text)
        i=paragraphs.index(text)
        self.assertIn('存续债券情况',paragraphs[i+1])
        self.assertEqual(paragraphs[i+2],'单位：万元')
        self.assertEqual(document.tables[-1].cell(1,1).text,'合成山湖')
        self.assertEqual(document.tables[-1].cell(1,5).text,'15.01')
        self.assertIn('待核',document.tables[-1].cell(1,2).text)
        result=verify(root,root/'clean.docx')
        summary=[p['disclosure'] for p in result['pending'] if p.get('reason')=='outstanding_security_issuer_conflict']
        self.assertEqual(summary,[text])
        document.paragraphs[i].text=text.replace('合成下属产业有限公司',ISSUER)
        document.save(root/'tampered.docx')
        self.assertFalse(verify(root,'tampered.docx')['ok'])

    def test_instrument_issuer_disclosure_preserves_the_calendar_of_its_balance(self):
        for definition,qualified in [('2034年6月31日',True),('2034年8月31日',False)]:
            with self.subTest(definition=definition):
                root,doc=self.run_case(history={},closing_definition=definition)
                paragraph=next(p.text for p in doc.paragraphs if '发行主体待核实' in p.text)
                self.assertEqual('仍有合并账面余额' in paragraph,not qualified)
                self.assertEqual('时点待核实' in paragraph,qualified)
                self.assertIn('合成甲债',paragraph)
                self.assertIn(paragraph,[p.get('disclosure') for p in verify(root,root/'clean.docx')['pending']])

    def test_no_issuer_conflict_for_equivalent_names_or_different_security(self):
        for history in ({'issuer':ISSUER},{'ambiguous_alias':True},{'name':'另一只债'},
                        {'size':'16.00'},{'rate':'3.00'},{'term':'2032/1/1-2037/1/1'},
                        {'primary_term':'2032/1/1-2037/1/1'},{'issuer':'未定义简称'}):
            with self.subTest(history=history):
                _,document=self.run_case(history=history)
                self.assertFalse(any('发行主体' in p.text and '待核实' in p.text for p in document.paragraphs))

    def test_conflicting_subsidiary_in_primary_table_keeps_its_recorded_issuer(self):
        _,d=self.run_case(history={'primary_issuer':'合成下属','issuer':ISSUER})
        text=next(p.text for p in d.paragraphs if '发行主体待核实' in p.text)
        self.assertIn('原稿表2-2列示发行人为合成下属产业有限公司',text)
        self.assertIn('表1-2列示发行人为'+ISSUER,text)
        self.assertEqual(d.tables[-1].cell(1,1).text,'合成下属')
        self.assertEqual(d.tables[-1].cell(1,5).text,'15.00')

    def test_explicit_historical_issue_date_is_disclosed_beside_its_original_sentence_and_in_summary(self):
        root,d=self.run_case(issue={})
        paragraphs=[p.text for p in d.paragraphs]
        i=next(i for i,s in enumerate(paragraphs) if s.startswith('发行人于2031年2月2日发行'))
        text=paragraphs[i+1]
        for token in ('合成甲债','发行日期','2031年2月2日','2031年2月1日','待核实'):
            self.assertIn(token,text)
        pending=[p for p in verify(root,root/'clean.docx')['pending'] if p.get('reason')=='historical_security_issue_date_conflict']
        self.assertEqual([p.get('disclosure') for p in pending],[text])
        d.paragraphs[i+1].text=text.replace('2031年2月1日','2031年2月2日')
        d.save(root/'displaced.docx')
        self.assertFalse(verify(root,'displaced.docx')['ok'])

    def test_other_date_fields_proposed_issue_and_ambiguous_mappings_do_not_imply_issue_date(self):
        tail=ISSUER+'2031年非公开发行公司债券（第一期），发行规模为15.00万元。'
        cases=[{'claim':'发行人于2031年2月2日'+v+tail} for v in ('起息','兑付','簿记','缴款','上市','拟发行')]
        cases.extend([{'claim':'发行人于2031年2月1日发行'+tail},
                      {'claim':'发行人于2031年2月7日发行'+tail},
                      {'claim':'发行人于2031年2月2日发行'+tail.replace('15.00','20.00')},
                      {'claim':'发行人于2031年2月2日发行'+tail.replace(ISSUER,'其他发行人有限公司')},
                      {'ambiguous':True}])
        for case in cases:
            with self.subTest(case=case):
                _,d=self.run_case(issue=case)
                self.assertFalse(any('发行日期' in p.text and '待核实' in p.text for p in d.paragraphs))

    def test_explicit_security_name_identifies_the_issue_among_same_year_tranches(self):
        for claim in ('发行人于2031年2月7日发行‘合成甲债’，发行规模15万元。',
                      '发行人于2031年2月7日发行了“合成甲债”。'):
            with self.subTest(claim=claim):
                root,document=self.run_case(issue={'ambiguous':True,'claim':claim})
                pending=[p for p in verify(root,root/'clean.docx')['pending'] if p.get('reason')=='historical_security_issue_date_conflict']
                self.assertEqual(len(pending),1)
                self.assertTrue(all(t in pending[0]['disclosure'] for t in ('合成甲债','2031年2月7日','2031年2月1日')))
                paragraphs=[p.text for p in document.paragraphs]
                self.assertEqual(paragraphs[paragraphs.index(claim)+1],pending[0]['disclosure'])

    def test_short_name_does_not_match_another_security_or_a_different_date_field(self):
        for claim in ('发行人于2031年2月7日发行“另一只债”，发行规模15万元。',
                      '发行人于2031年2月7日发行“合成甲债”，发行规模20万元。',
                      '发行人于2031年2月7日拟发行“合成甲债”，发行规模15万元。',
                      '发行人于2031年2月7日为“合成甲债”起息，发行规模15万元。',
                      '发行人于2031年2月1日发行“合成甲债”。'):
            with self.subTest(claim=claim):
                _,document=self.run_case(issue={'claim':claim})
                self.assertFalse(any('发行日期' in p.text and '待核实' in p.text for p in document.paragraphs))

    def test_conflicting_explicit_tranche_blocks_the_full_title_fallback(self):
        for key in (ISSUER+'2031年非公开发行公司债券（第二期）','合成山湖（第二期）'):
            with self.subTest(key=key):
                _,d=self.run_case(issue={'security':key})
                self.assertFalse(any('发行日期存在差异' in p.text for p in d.paragraphs))

    def test_scenario_scope_and_explicit_date_corrections(self):
        claim='发行人于2031年2月7日发行“合成甲债”。'
        for options in ({'section':'三、假设发行情景'},
                        {'before':['以下为假设情景，仅用于计算示例。','金额单位为万元。']},
                        {'claim':claim+'以上为测算示例，并非实际发行记录。'},
                        {'claim':claim+'前述为原定日期，实际发行日期为2031年2月1日。'}):
            with self.subTest(options=options):
                _,d=self.run_case(issue={'claim':claim,**options})
                self.assertFalse(any('发行日期存在差异' in p.text for p in d.paragraphs))
        _,d=self.run_case(issue={'claim':claim+'前述为原定日期，实际发行日期为2031年2月4日。'})
        text,=[p.text for p in d.paragraphs if '发行日期存在差异' in p.text]
        self.assertIn('2031年2月4日',text)
        self.assertNotIn('2031年2月7日',text)

    def test_every_named_issue_in_one_paragraph_is_checked_once(self):
        second='发行人于2032年1月3日发行“合成乙债”。'
        for day,separator,labels in [('1','。',['合成乙债']),('7','；',['合成甲债','合成乙债']),
                                     ('7','，',['合成甲债','合成乙债'])]:
            with self.subTest(day=day,separator=separator):
                first=f'发行人于2031年2月{day}日发行“合成甲债”'+separator
                middle=second if separator!='，' else second.removeprefix('发行人')
                root,d=self.run_case(issue={'claim':first+middle+second})
                verified=verify(root,root/'clean.docx')
                pending=[p for p in verified['pending'] if p.get('reason')=='historical_security_issue_date_conflict']
                self.assertEqual(len(pending),len(labels))
                paragraphs=[p.text for p in d.paragraphs]
                for label in labels:
                    text,=[p['disclosure'] for p in pending if label in p['disclosure']]
                    self.assertEqual(paragraphs.count(text),1)

    def test_issue_correction_belongs_to_the_named_security_and_event(self):
        cases=[
            ('2031年2月1日','“合成乙债”的实际发行日期为2032年1月3日。',None),
            ('2031年2月7日','另据公告，“合成乙债”的实际发行日期为2031年2月1日。','2031年2月7日'),
            ('2031年2月7日','据《合成乙债发行结果公告》，实际发行日期为2031年2月1日。','2031年2月7日'),
            ('2031年2月7日','“合成甲债”的发行日期更正为2031年2月1日。',None),
            ('2031年2月1日','“合成甲债”的发行日期更正为2031年2月4日。','2031年2月4日'),
            ('2031年2月7日','承销商另行说明其他债券的安排，实际发行日期为2031年2月1日。','2031年2月7日'),
            ('2031年2月7日','“合成甲债”的实际发行日期为2031年2月1日的说法已被撤回。','2031年2月7日'),
            ('2031年2月7日','前述为原定日期，实际发行日期为2031年2月3日。上述更正已被撤回。',None),
        ]
        for day,tail,expected in cases:
            claim=f'发行人于{day}发行“合成甲债”。'+tail
            with self.subTest(claim=claim):
                root,doc=self.run_case(issue={'claim':claim})
                shown=[p.text for p in doc.paragraphs if '发行日期存在差异' in p.text]
                self.assertEqual(len(shown),int(expected is not None))
                if expected:
                    self.assertIn('原稿前述发行记录列示'+expected,shown[0])

    def test_result_announcement_can_introduce_an_explicit_issuer(self):
        body='于2031年2月7日发行“合成甲债”。'
        for prefix,expected in (('根据发行结果公告，发行人',1),('据发行结果公告，本公司',1),
                                ('根据发行结果公告，',0),('根据测算示例，发行人',0),
                                ('第三方尚未证实，发行人',0),('根据发行结果公告，子公司',0),
                                ('根据《同行年报》，发行人',0),('根据《合成甲债发行结果公告》，发行人',1),
                                ('根据《合成乙债发行结果公告》，发行人',0)):
            with self.subTest(prefix=prefix):
                _,doc=self.run_case(issue={'claim':prefix+body})
                self.assertEqual(sum('发行日期存在差异' in p.text for p in doc.paragraphs),expected)

    def test_denial_of_issuance_and_correction_of_the_original_record(self):
        stated='2031年2月7日'
        for tail,expected in (
                ('但该次发行已取消，实际未发行。',None),
                ('实际未发行。',None),
                ('发行人否认已发行该券。',None),
                ('该券最终未能完成发行。',None),
                ('发行人已取消“合成甲债”的发行。',None),
                ('该次发行后来另有调整，发行人确认本次并未实际发行。',None),
                ('该券实际发行日期尚待核实，现有材料无法确认日期。',None),
                ('原稿所述发行记录有误，实际发行日期为2031年2月1日。',None),
                ('前述发行日期记载有误，实际发行日期为2031年2月4日。','2031年2月4日'),
                ('原稿所述发行记录有误，现有材料不足以确认实际日期。',None),
                ('“合成乙债”的发行已取消，实际未发行。',stated),
                ('“合成乙债”并非实际发行。',stated),
                ('该次发行的公告已撤回。',stated),
                ('前述日期更正已被撤回。',stated),
                ('材料不足以证明该次发行已取消。',stated),
                ('发行人并未取消该次发行。',stated),
                ('另据承销商说明，“合成甲债”的本次发行已取消。',None),
                ('原稿所述发行记录有误，“合成乙债”的实际发行日期为2031年2月4日。',None)):
            with self.subTest(tail=tail):
                claim=f'发行人于{stated}发行“合成甲债”，'+tail
                root,doc=self.run_case(issue={'claim':claim})
                shown=[p.text for p in doc.paragraphs if '发行日期存在差异' in p.text]
                check=verify(root,root/'clean.docx')
                pending=[p['disclosure'] for p in check['pending'] if p.get('reason')=='historical_security_issue_date_conflict']
                self.assertEqual(shown,pending)
                self.assertEqual(len(shown),int(expected is not None))
                if expected:
                    self.assertIn('原稿前述发行记录列示'+expected,shown[0])

    def test_explicit_nonactual_section_still_masks_embedded_issue_claims(self):
        body='发行人于2031年2月7日发行“合成甲债”。'
        for issue in ({'section':'三、并非实际的历史债券发行情况','claim':body},
                      {'before':['以下并非实际发行记录。'],'claim':body},
                      {'before':['以下内容并非实际发行记录。'],'claim':body},
                      {'before':['以下表述均并非实际发行情况，仅用于说明。'],'claim':body},
                      {'before':['为便于说明，下列文字不代表实际发生的债券发行。'],'claim':body}):
            with self.subTest(issue=issue):
                _,doc=self.run_case(issue=issue)
                self.assertFalse(any('发行日期存在差异' in p.text for p in doc.paragraphs))

    def test_denial_applies_to_its_subject_and_physical_extent(self):
        body='发行人于2031年2月7日发行“合成甲债”。'
        cases=[({'claim':body+'本段所述“合成乙债”并非实际发行。'},True),
               ({'claim':body+'本段所述“合成甲债”并非实际发行。'},False),
               ({'before':['本段内容并非实际发行记录，仅为说明。'],'claim':'根据发行结果公告，'+body},True),
               ({'claim':'本段内容并非实际发行记录。'+body},False),
               ({'claim':body+'本段内容并非实际发行记录。'},False),
               ({'claim':body+'下列文字不代表实际发生的债券发行。'},True),
               ({'before':['下列文字不代表实际发生的债券发行。'],'claim':body},False)]
        for issue,expected in cases:
            with self.subTest(issue=issue):
                root,doc=self.run_case(issue=issue)
                found=[p.text for p in doc.paragraphs if '发行日期存在差异' in p.text]
                self.assertEqual(len(found),int(expected))
                self.assertEqual(found,[p['disclosure'] for p in verify(root,root/'clean.docx')['pending']
                                        if p.get('reason')=='historical_security_issue_date_conflict'])

    def test_net_balance_includes_both_maturities_and_preserves_original_terms(self):
        root,d=self.run_case()
        self.assertIn('表2-2 截至2034年8月末发行人存续债券情况',[p.text for p in d.paragraphs])
        table=d.tables[-1]
        self.assertEqual([row.cells[-1].text for row in table.rows[1:]],['15.01','5.01','20.02'])
        self.assertTrue(table.cell(1,2).text.startswith('2031/2/1-2036/2/2'))
        self.assertIn('待核',table.cell(1,2).text)
        self.assertEqual(table.cell(2,2).text,'2032/1/1-2035/1/1')
        table.cell(2,5).text='0.00'
        d.save(root/'tampered.docx')
        self.assertFalse(verify(root,'tampered.docx')['ok'])

    def test_unreconciled_rollforward_and_unidentified_borrower_preserve_date(self):
        for mode in ('shift','unknown_issuer','bad_opening_due','future_issue'):
            with self.subTest(mode=mode):
                _,d=self.run_case(mode)
                self.assertIn('表2-2 截至2034年4月末发行人存续债券情况',[p.text for p in d.paragraphs])
                self.assertEqual(d.tables[-1].cell(3,5).text,'20.00')

    def test_existing_current_amount_keeps_original_warning_without_losing_sibling_checks(self):
        for mode in ('current_wrong','existing_gap'):
            with self.subTest(mode=mode):
                root,d=self.run_case(mode)
                self.assertEqual(d.tables[-1].cell(1,5).text,'本期未核实（原2034-08-31列示15.00）')
                self.assertEqual(d.tables[-1].cell(2,5).text,'5.01')
                d.tables[-1].cell(2,5).text='4.99'
                d.save(root/'tampered.docx')
                self.assertFalse(verify(root,'tampered.docx')['ok'])

    def test_existing_bond_balances_are_marked_when_the_note_control_fails(self):
        root,d=self.run_case('current_without_reconciled_note')
        for r,v in enumerate(('15.00','5.01','20.02'),1):
            self.assertEqual(d.tables[-1].cell(r,5).text,'本期未核实（原2034-08-31列示'+v+'）')
        d.tables[-1].cell(2,5).text='5.01'
        d.save(root/'unmarked.docx')
        self.assertFalse(verify(root,'unmarked.docx')['ok'])

    def test_confirmed_original_term_clears_an_obsolete_difference_marker(self):
        root,d=self.run_case('resolved_term')
        self.assertEqual(d.tables[-1].cell(1,2).text,'2031/2/1-2036/2/1')
        self.assertEqual(d.tables[-1].cell(1,5).text,'15.01')

    def test_existing_current_schedule_with_another_borrower_marks_unverified_balances(self):
        root,d=self.run_case('current_unknown_issuer')
        table=d.tables[-1]
        self.assertEqual(table.cell(2,1).text,'第三方')
        for r,v in enumerate(('15.00','5.01','20.02'),1):
            self.assertEqual(table.cell(r,5).text,'本期未核实（原2034-08-31列示'+v+'）')
        table.cell(3,5).text='20.02'
        d.save(root/'unmarked.docx')
        self.assertFalse(verify(root,'unmarked.docx')['ok'])
