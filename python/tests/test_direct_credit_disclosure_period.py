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


ISSUER='合成岚泰建设有限公司'
KIND='credit_disclosure_period'
RULES=(
    '授信及债券清单更新到实际证据时点。',
    '字段/材料：`ratings`, `bank_facilities`, `outstanding_bonds`, `defaults`。',
    '授信区分总额、已用和可用，注明时点及用户陈述/核验状态。',
    '- [sse-application-2023 / P00217](../../verification/2026-09-26/sources/sse-application-2023.md#p00217)',
    '- [sse-application-2023 / P00218](../../verification/2026-09-26/sources/sse-application-2023.md#p00218)',
    '不把历史“无重大事项”当作当期证据。',
    '更新业务、债务、信用、担保、受限、诉讼和期后事项，再更新本期募资及发行参数。')
BANK='截至2035年6月末，发行人在各家银行融资渠道总额度为12.5亿元，其中：已使用授信额度10亿元，尚余授信额度为2.5亿元。'
GROUP='截至2035年6月末，发行人及其子公司在主要合作银行的授信总额度16亿元，已使用12亿元，尚有可用额度为4亿元。发行人通畅的融资渠道可保障本期债券的到期本息偿还。'
CREDIT=f'根据中国人民银行征信中心2035年9月17日出具的《{ISSUER}企业信用报告》显示，发行人不存在逾期未结清的贷款。'
CLIENT='截至2035年6月末，发行人与主要客户发生业务往来时未发生严重违约情况。'
RISK='发行人目前资信状况良好，在与主要客户发生重要业务往来时，未曾发生严重违约行为，严格执行经济合同，履行相关的合同义务。如果市场发生不利变化，发行人可能无法履行与客户订立的业务合同。'
LEGAL='若发行人未履行本合同规定的义务，债券持有人可以要求其承担违约责任。'
RECOVERY='发行人财政部门款项的本期实际回款待核。'
FACILITY=f'截至2035年9月30日，{ISSUER}各家银行授信总额为90万元，已使用授信额度30万元，剩余可用授信额度60万元，其中20万元仅限项目采购。'
DEBT=f'2033年1月1日至2035年9月30日，{ISSUER}及其主要子公司未发生债务违约或延期支付本息的情况。'
CUSTOMER=f'2035年1-9月，{ISSUER}与主要客户发生业务往来时未发生严重违约情况。'


class CreditPeriod(unittest.TestCase):
    def test_current_credit_assessment_and_refinancing_are_separate_from_limits_and_customer_performance(self):
        assessment = '截至目前，发行人整体资信情况较好，未来债券滚动发行、借新还旧的可行性也较高。'
        future = BANK + assessment
        root, _, ops = self.job(entries=(FACILITY,CUSTOMER),sites=(future,RISK,CLIENT,BANK))
        items = json.loads((root/prepare(root)['ledger']).read_bytes())['obligations']
        judgments = {item['old']:item for item in items if item['kind']=='credit_assessment_period'}
        self.assertEqual(set(judgments),{future,RISK})
        apply_protected_edits(root/'draft.docx',root/'review.docx',root/'clean.docx','review',ops)
        pending = {p['id']:p.get('disclosure') for p in verify(root,root/'clean.docx')['pending']}
        output = [p.text for p in Document(root/'clean.docx').paragraphs]
        for old,item in judgments.items():
            disclosure = pending[item['id']]
            self.assertIn(disclosure,output)
            self.assertIn(old,output)
            for term in ('原稿','整体资信','2035年9月30日','待核'):
                self.assertIn(term,disclosure)
        self.assertIn('借新还旧',judgments[future]['expected'])
        self.assertNotIn('借新还旧',judgments[RISK]['expected'])
        credit=f'截至2035年9月30日，《青山资信评估报告》认为{ISSUER}整体资信状况较差。'
        roll=f'截至2035年9月30日，《山海再融资专项核查报告》载明{ISSUER}滚动发行、借新还旧的可行性有限。'
        for evidence,missing in (((credit,roll),False),((credit,),True),
            ((credit,roll,f'{ISSUER}《山海再融资专项核查报告》已经撤回。'),True),
            ((credit,roll,f'{ISSUER}已撤回《山海再融资专项核查报告》。'),True),
            ((credit,roll,f'{ISSUER}已收回《山海再融资专项核查报告》，该报告不再有效。'),True),
            ((credit,roll,f'{ISSUER}《山海再融资专项核查报告》已收回。'),True),
            ((credit,roll,f'{ISSUER}已撤回此前出具的《山海再融资专项核查报告》。'),True),
            ((credit,roll,f'{ISSUER}已收回《山海再融资专项核查报告》的纸质原件，报告结论仍有效。'),False),
            ((credit,roll,f'若{ISSUER}已撤回《山海再融资专项核查报告》，请重新核查。'),False),
            ((credit,roll,f'{ISSUER}尚未撤回《山海再融资专项核查报告》。'),False)):
            root, _, _ = self.job(entries=evidence,sites=(future,))
            items = json.loads((root/prepare(root)['ledger']).read_bytes())['obligations']
            item=next(i for i in items if i['kind']=='credit_assessment_period')
            self.assertEqual(item['disclosed_gap'],missing)
            self.assertIn('整体资信状况较差',item['expected'])
            self.assertEqual('可行性有限' in item['expected'],not missing)

    def job(self, entries=(), *, rules=RULES, sites=(BANK,GROUP,CREDIT,CLIENT,RISK), role='other',
            facilities=(), facility_format='xlsx', after_table=(), independent=()):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        draft=Document()
        draft.add_heading('释义',level=1)
        draft.add_paragraph('在本募集说明书中，除非文中另有所指，下列词语具有如下含义：')
        grid(draft,[['发行人/本公司','指',ISSUER],['最近两年及一期','指','2033年度、2034年度和2035年1-6月']])
        draft.add_heading('发行人资信情况',level=1)
        for line in (*sites,LEGAL,RECOVERY):
            draft.add_paragraph(line)
        draft.save(root/'draft.docx')
        book=Workbook()
        sheet=book.active
        sheet.title='合并现金流量表'
        for row in (('合并现金流量表',),('编制单位：'+ISSUER,'2035年1-9月','单位：万元'),
                    ('项目','本期金额','上期金额'),('偿还债务支付的现金',32,20)):
            sheet.append(row)
        income=book.create_sheet('合并利润表')
        for row in (('合并利润表',),('编制单位：'+ISSUER,'2035年1-9月','单位：万元'),
                    ('项目','本期金额','上期金额'),('营业收入',23,20)):
            income.append(row)
        if facilities and facility_format=='xlsx':
            credit=book.create_sheet('银行授信')
            for row in facilities:
                credit.append(row)
            for line in after_table:
                credit.append([line])
        book.save(root/'current.xlsx')
        book.close()
        doc=Document()
        for line in entries or ['说明']:
            doc.add_paragraph(line)
        if facilities and facility_format=='docx':
            doc.add_paragraph(facilities[0][0])
            doc.add_paragraph(facilities[1][0])
            grid(doc,facilities[2:])
            for line in after_table:
                doc.add_paragraph(line)
        doc.save(root/'evidence.docx')
        if independent:
            annex=Document()
            for line in independent:
                annex.add_paragraph(line)
            annex.save(root/'confirmation.docx')
        (root/'method.md').write_text('\n'.join(rules),encoding='utf-8')
        def pin(name,role):
            return dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest())
        before=[dict(end=d,scope='consolidated') for d in ('2033-12-31','2034-12-31','2035-06-30')]
        after=[*before[:-1],dict(end='2035-09-30',scope='consolidated')]
        original=pin('draft.docx','historical')
        original.update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='5'*64,baseline_path='draft.docx',baseline_sha256=original['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=after)),
                  materials=[original,pin('current.xlsx','audit'),pin('evidence.docx',role)],
                  knowledge=[dict(local_path='method.md',sha256=pin('method.md','knowledge')['sha256'])])
        if independent:
            data['materials'].append(pin('confirmation.docx','other'))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        bundle=prepare(root)
        load=lambda key:json.loads((root/bundle[key]).read_bytes())
        return root,{o['old']:o for o in load('ledger')['obligations'] if o['kind']==KIND},load('plan')['operations']

    def test_partial_sources_and_conditional_terms_survive_and_match_word_summary(self):
        root,items,ops=self.job()
        self.assertEqual(set(items),{BANK,GROUP,CREDIT,CLIENT,RISK})
        for key in (BANK,GROUP):
            self.assertIn('银行',items[key]['gap_summary'])
            self.assertIn('限制',items[key]['gap_summary'])
            self.assertIn('2035年9月30日',items[key]['gap_summary'])
        self.assertIn('320,000.00元',items[CREDIT]['expected'])
        for text in ('2035年9月17日','发行人本级','主要子公司','已结清','延期支付本息'):
            self.assertIn(text,items[CREDIT]['gap_summary'])
        for key in (CLIENT,RISK):
            self.assertIn('2035年6月30日',items[key]['expected'])
            self.assertIn('主要客户',items[key]['gap_summary'])
            self.assertIn('合同履行台账',items[key]['gap_summary'])
        self.assertIn('draft.docx#'+items[CLIENT]['location'],items[RISK]['evidence'])
        marked,clean=root/'rev.docx',root/'clean.docx'
        apply_protected_edits(root/'draft.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'draft.docx',marked,clean,'QA',ops)['status'],'passed')
        document=Document(clean)
        lines=[p.text for p in document.paragraphs]
        for original,item in items.items():
            self.assertEqual(lines[lines.index(original)+1],item['expected'])
        self.assertEqual(lines.count(LEGAL),1)
        self.assertEqual(lines.count(RECOVERY),1)
        checked=verify(root,clean)
        self.assertTrue(checked['ok'],checked['issues'])
        delivered={p['id']:p.get('disclosure') for p in checked['pending']}
        self.assertTrue(all(delivered[i['id']]==i['gap_summary'] for i in items.values()))
        next(p for p in document.paragraphs if p.text==items[CREDIT]['expected']).text='期间均正常。'
        document.save(clean)
        self.assertFalse(verify(root,clean)['ok'])

    def test_complete_scoped_dated_sources_report_their_actual_claims_and_restrictions(self):
        _,items,_=self.job([FACILITY,DEBT,CUSTOMER])
        self.assertFalse(items[BANK]['disclosed_gap'])
        for word in ('90万元','30万元','60万元','20万元仅限项目采购'):
            self.assertIn(word,items[BANK]['expected'])
        self.assertTrue(items[GROUP]['disclosed_gap'])
        self.assertFalse(items[CREDIT]['disclosed_gap'])
        self.assertIn('未发生债务违约或延期支付本息',items[CREDIT]['expected'])
        for key in (CLIENT,RISK):
            self.assertFalse(items[key]['disclosed_gap'])
            self.assertIn('未发生严重违约',items[key]['expected'])
        for key in (BANK,CREDIT,RISK):
            self.assertTrue(any(r.startswith('evidence.docx#docx/p/') for r in items[key]['evidence']))

    def test_limits_do_not_establish_a_full_period_or_supply_a_blanket_negative(self):
        _,items,_=self.job([FACILITY.replace('9月30日','6月30日'),DEBT.replace('及其主要子公司',''),
                            CUSTOMER.replace('1-9月','9月'),DEBT.replace('2033年','2035年'),
                            CUSTOMER.replace(ISSUER,'合成其他有限公司')])
        for item in items.values():
            self.assertTrue(item['disclosed_gap'])
        _,items,_=self.job([FACILITY,DEBT,CUSTOMER],role='reference')
        self.assertTrue(all(i['disclosed_gap'] for i in items.values()))
        _,items,_=self.job([FACILITY,FACILITY.replace('90万元','84万元').replace('60万元','54万元'),
                            CUSTOMER,CUSTOMER.replace('未发生','曾发生')])
        self.assertIn('不一致',items[BANK]['gap_summary'])
        self.assertIn('不一致',items[CLIENT]['gap_summary'])

    def test_conditional_and_foreign_claims_and_rules_do_not_trigger(self):
        self.assertEqual(self.job(rules=['资信情况示例'])[1],{})
        self.assertEqual(self.job(sites=(LEGAL,RECOVERY,'若发行人与主要客户发生严重违约情况，应采取措施。',
            BANK.replace('发行人','担保人'),CREDIT.replace(ISSUER,'别家有限公司'),
            '根据会计政策，若主要客户未履行合同则可能发生信用损失。'))[1],{})
        _,items,_=self.job(sites=(RISK,CLIENT.replace('未发生','发生过')))
        self.assertIn('未载明核查日期',items[RISK]['gap_summary'])

    def test_material_default_that_has_since_been_settled_is_not_erased(self):
        event=f'2035年8月7日，{ISSUER}发生银行贷款逾期，已于2035年8月20日结清。'
        withdrawn=FACILITY.replace('剩余可用授信额度60万元，其中20万元仅限项目采购','银行已撤销剩余授信承诺')
        _,items,_=self.job([event,withdrawn])
        for phrase in ('2035年8月7日','银行贷款逾期','2035年8月20日结清'):
            self.assertIn(phrase,items[CREDIT]['expected'])
        self.assertTrue(items[CREDIT]['disclosed_gap'])
        self.assertIn('已撤销',items[BANK]['expected'])
        self.assertNotIn('60万元',items[BANK]['expected'])

    def test_scoped_schedule_has_an_explicit_available_column_and_printed_restrictions(self):
        table=[['截至2035年9月末'+ISSUER+'主要银行授信情况表'],['单位：万元'],
            ['授信银行','授信额度','已使用额度','剩余可用额度','使用限制'],
            ['东岸银行','70','20','50','仅限原料采购'],['西港银行','30','20','10','无用途限制'],
            ['合计','100','40','60','']]
        for fmt in ('xlsx','docx'):
            with self.subTest(fmt=fmt):
                _,items,_=self.job(facilities=table,facility_format=fmt)
                self.assertFalse(items[BANK]['disclosed_gap'])
                for phrase in ('100万元','40万元','60万元','仅限原料采购'):
                    self.assertIn(phrase,items[BANK]['expected'])
                self.assertTrue(any(('#xlsx/' if fmt=='xlsx' else '#docx/t/') in r for r in items[BANK]['evidence']))
        for change in ((2,3,'未使用额度'),(4,4,'待核'),(5,2,'43'),(0,0,'截至2035年8月末'+ISSUER+'主要银行授信情况表')):
            rows=[r.copy() for r in table]
            row,col,value=change
            rows[row][col]=value
            self.assertTrue(self.job(facilities=rows)[1][BANK]['disclosed_gap'])
        table[-1][-1]='剩余额度已冻结'
        _,items,_=self.job(facilities=table)
        self.assertIn('合计栏注明剩余额度已冻结',items[BANK]['gap_summary'])
        explicit=FACILITY.replace('截至2035年9月30日，'+ISSUER,ISSUER+'截至2035年9月30日，').replace(
            '60万元，其中20万元仅限项目采购','55万元，另有5万元已冻结')
        _,items,_=self.job([explicit])
        self.assertFalse(items[BANK]['disclosed_gap'])
        self.assertIn('另有5万元已冻结',items[BANK]['expected'])

    def test_scoped_formal_withdrawals_remove_the_old_finding_from_word_and_delivery_note(self):
        examples=[
            (BANK,FACILITY,'更正说明：上述授信情况说明已撤回，授信额度及剩余可用金额尚待重新核实。','60万元'),
            (CREDIT,DEBT,'更正说明：上述债务履约核查结论已撤回，发行人及其主要子公司的债务违约状态尚待复核。','未发生债务违约'),
            (CLIENT,CUSTOMER,'说明：上述客户合同履约结论已撤回。','未发生严重违约')]
        for key,claim,correction,invalid in examples:
            with self.subTest(key=key):
                root,items,ops=self.job([claim,correction])
                item=items[key]
                self.assertTrue(item['disclosed_gap'])
                self.assertNotIn(invalid,item['expected'])
                self.assertIn('已撤回',item['gap_summary'])
                for loc in ('evidence.docx#docx/p/0','evidence.docx#docx/p/1'):
                    self.assertIn(loc,item['evidence'])
                apply_protected_edits(root/'draft.docx',root/'marked.docx',root/'clean.docx','review',ops)
                self.assertIn(item['expected'],[p.text for p in Document(root/'clean.docx').paragraphs])
                checked=verify(root,root/'clean.docx')
                self.assertTrue(checked['ok'],checked['issues'])
                self.assertTrue(any(p.get('disclosure')==item['gap_summary'] for p in checked['pending']))
                _,again,_=self.job([claim,correction],independent=[claim])
                self.assertFalse(again[key]['disclosed_gap'])
                self.assertIn('confirmation.docx#docx/p/0',again[key]['evidence'])
        foreign='更正说明：合成其他工业有限公司的授信情况说明已撤回。'
        _,items,_=self.job([FACILITY,foreign],independent=['说明：上述授信情况说明已撤回。'])
        self.assertFalse(items[BANK]['disclosed_gap'])
        for boundary in ('核查对象：合成其他工业有限公司',FACILITY.replace(ISSUER,'合成其他工业有限公司')):
            _,items,_=self.job([FACILITY,boundary,'说明：上述授信情况说明已撤回。'])
            self.assertFalse(items[BANK]['disclosed_gap'])
        _,items,_=self.job([FACILITY+'更正说明：上述授信情况说明已撤回。'])
        self.assertIn('已撤回',items[BANK]['gap_summary'])
        self.assertNotIn('60万元',items[BANK]['expected'])
        _,items,_=self.job([FACILITY,'更正说明：上述授信情况说明已撤回，剩余额度尚未核实。'])
        self.assertIn('已撤回',items[BANK]['gap_summary'])
        group=FACILITY.replace(ISSUER,ISSUER+'及其子公司')
        _,items,_=self.job([FACILITY,group,'更正说明：上述发行人及其子公司的授信情况说明已撤回。'])
        self.assertFalse(items[BANK]['disclosed_gap'])
        self.assertTrue(items[GROUP]['disclosed_gap'])

    def test_schedule_withdrawal_cites_the_notice_and_a_replacement_can_supply_the_amount(self):
        table=[['截至2035年9月末'+ISSUER+'主要银行授信情况表'],['单位：万元'],
            ['授信银行','授信额度','已使用额度','剩余可用额度','使用限制'],
            ['南岸银行','90','30','60','仅限原料采购'],['合计','90','30','60','']]
        for fmt,notice in (('xlsx','current.xlsx#xlsx/'),('docx','evidence.docx#docx/p/4')):
            with self.subTest(fmt=fmt):
                _,items,_=self.job(facilities=table,facility_format=fmt,after_table=['更正说明：上述银行授信情况表已作废。'])
                self.assertTrue(items[BANK]['disclosed_gap'])
                self.assertIn('已作废',items[BANK]['gap_summary'])
                self.assertTrue(any(r.startswith(notice) and (fmt=='docx' or r.endswith('/A6')) for r in items[BANK]['evidence']))
        replacement=FACILITY.replace('90万元','80万元').replace('60万元','50万元')
        _,items,_=self.job([FACILITY,'说明：上述授信情况说明已撤回。',replacement])
        self.assertFalse(items[BANK]['disclosed_gap'])
        self.assertIn('50万元',items[BANK]['expected'])
        self.assertNotIn('60万元',items[BANK]['expected'])

    def test_drawdown_denial_and_unknown_conditions_do_not_promote_a_nominal_amount(self):
        for condition in ('银行已拒绝提款，全部额度暂停支用','截至当日本额度尚未生效','另有提款条件，详见未附补充协议'):
            with self.subTest(condition=condition):
                _,items,_=self.job([FACILITY.replace('其中20万元仅限项目采购',condition)])
                item=items[BANK]
                self.assertTrue(item['disclosed_gap'])
                self.assertIn('60万元',item['expected'])
                self.assertNotRegex(item['expected'],r'可用(?:授信)?额度(?:为)?60万元')
                self.assertIn(condition.split('，')[0],item['expected'])

    def test_all_subsidiaries_cover_major_subsidiaries_and_a_cured_event_conflicts(self):
        for phrase in ('及其子公司','及全部子公司','及其所有子公司'):
            with self.subTest(phrase=phrase):
                claim=DEBT.replace('及其主要子公司',phrase)
                _,items,_=self.job([claim])
                self.assertFalse(items[CREDIT]['disclosed_gap'])
                self.assertIn('未发生债务违约',items[CREDIT]['expected'])
                _,conflict,_=self.job([claim,f'2035年8月7日，{ISSUER}发生银行贷款逾期，已结清。'])
                self.assertIn('不一致',conflict[CREDIT]['gap_summary'])
        _,items,_=self.job([DEBT.replace('及其主要子公司','及其部分子公司')])
        self.assertTrue(items[CREDIT]['disclosed_gap'])
