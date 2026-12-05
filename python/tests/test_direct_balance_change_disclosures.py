import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from decimal import Decimal as D
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits

RULE=('按所供沪深申请文件指引，对最近一年及最近一期末占总资产10%以上的资产项目、占总负债10%以上的负债项目'
      '及变化幅度30%以上的项目核对分析。上交所3.7.3要求分析变动及原因，深交所分别要求构成和变动分析。'
      '原文“以上/超过”逐条保留，边界及零/负基数复核；它们是有具体来源的披露触发。')
ISSUER='合成会计研究集团有限公司'
ACCOUNT='长期待摊费用'
def grid(d,rows):
    t=d.add_table(rows=len(rows),cols=len(rows[0]))
    for r,line in enumerate(rows):
        for i,v in enumerate(line):t.cell(r,i).text=str(v)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

class BalanceChangeDisclosures(unittest.TestCase):
    def test_share_does_not_become_subject_of_balance_change(self):
        from bondbuddy_file_authoring.direct_balance_change_disclosures import text_for
        for covered,previous in [({'balance'},1000),({'balance','delta'},1000),
                                 (set(),1600),({'balance','rate'},1600)]:
            with self.subTest(covered=covered,previous=previous):
                result=text_for('其他应收款','2035-09-30',D(1250),'2034-12-31',
                                D(previous),'资产',D(5000),'',covered,True,'')
                self.assertIn('占总资产的比例为25.00%',result)
                self.assertIn('余额较2034年末',result)
                self.assertNotRegex(result,r'比例为[\d.]+%[，、]较')
        for previous,description in [(0,'零'),(-100,'负')]:
            with self.subTest(previous=previous):
                result=text_for('其他应收款','2035-09-30',D(1250),'2034-12-31',
                                D(previous),'资产',D(5000),'',{'balance','delta'},True,'')
                self.assertIn('余额的年初基数为'+description,result)

    def job(self,*,opening=10000,current=8000,rule=RULE,quarter='2034年9月末',note_owner=ISSUER,
            note_scope='合并',note_tail='',historical=None,existing='',formal_scope='合并',formal_owner=ISSUER,annual=False,
            expected_issues=(),independent_annual=False,definition='',composition=None):
        area=tempfile.TemporaryDirectory();self.addCleanup(area.cleanup);root=Path(area.name)
        old=Document();old.add_paragraph(ISSUER);old.add_paragraph('本募集说明书的财务数据均为合并口径。')
        old.add_heading('第五节 发行人财务情况',1);old.add_heading('非流动资产结构分析',2)
        old.add_paragraph('发行人非流动资产构成如下。')
        if existing:old.add_paragraph(existing)
        old.add_paragraph('表5-1 发行人合并资产负债表');old.add_paragraph('单位：元')
        before='2034年6月末' if not annual else '2034年9月末'
        v=opening if historical is None else historical
        rows=[['项目',before,'2033年末'],['货币资金','900000.00','900000.00'],
                  ['非流动资产：','',''],[ACCOUNT,'10000.00',f'{v:.2f}'],['其他非流动资产','90000.00','90000.00'],
                  ['资产总计','1000000.00',f'{990000+v:.2f}']]
        if independent_annual:
            for row,extra in zip(rows,['2032年末','900000.00','','20000.00','90000.00','1010000.00']):
                row.append(extra)
        grid(old,rows)
        old.save(root/'base.docx')
        book=Workbook();s=book.active;s.title=formal_scope+'资产负债表'
        for row in [[s.title],['编制单位：'+formal_owner,quarter,'单位：元'],['项目','附注','期末余额','年初余额'],
                    ['货币资金','',900000,900000],[ACCOUNT,'五、（一）',current,opening],
                    ['其他非流动资产','',90000,90000],['资产总计','',990000+current,990000+opening]]:s.append(row)
        book.save(root/'quarter.xlsx');book.close()
        if independent_annual:
            book=Workbook();s=book.active;s.title='合并资产负债表'
            for row in [[s.title],['编制单位：'+ISSUER,'2033年12月末','单位：元'],['项目','附注','期末余额','年初余额'],
                        ['货币资金','',900000,900000],[ACCOUNT,'五、（一）',opening,20000],
                        ['其他非流动资产','',90000,90000],['资产总计','',990000+opening,1010000]]:s.append(row)
            book.save(root/'year.xlsx');book.close()
        note=Document();note.add_paragraph(note_owner+('2034年度' if annual else '2034年1-9月')+'财务报表附注')
        note.add_paragraph('五、'+note_scope+'财务报表项目附注');note.add_paragraph('金额单位为人民币元。')
        if definition:note.add_paragraph('除另有说明，资产负债表项目“期末”指'+definition+'数据。')
        note.add_paragraph('（一）'+ACCOUNT)
        delta=round(opening-current,2)
        grid(note,composition or [['项目','年初余额','本期增加','本期摊销额','期末余额'],
                   ['房屋修理费',f'{opening:.2f}',f'{max(-delta,0):.2f}',f'{max(delta,0):.2f}',f'{current:.2f}'],
                   ['合计',f'{opening:.2f}',f'{max(-delta,0):.2f}',f'{max(delta,0):.2f}',f'{current:.2f}']])
        if note_tail:note.add_paragraph(note_tail)
        note.save(root/'note.docx')
        (root/'rule.md').write_text('\n'*322+rule,encoding='utf-8')
        target='2034-12-31' if annual else '2034-09-30'
        periods=[dict(end='2034-09-30' if annual else '2034-06-30',scope='consolidated')]
        mats=[dict(path=file,role=role,sha256=digest(root/file)) for file,role in [('base.docx','historical'),('quarter.xlsx','financial'),('note.docx','notes')]]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=periods)
        data=dict(materials=mats,input_hash='d'*64,baseline_path='base.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=periods,knowledge=[dict(local_path='rule.md',path='rule.md',sha256=digest(root/'rule.md'))],
                  target=dict(market='sse',offering='private',issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end=target,scope='consolidated')])))
        if independent_annual:
            mats.append(dict(path='year.xlsx',role='financial',sha256=digest(root/'year.xlsx')))
            periods.append(dict(end='2033-12-31',scope='consolidated'))
            data['target']['details']['target_reporting_periods'].append(dict(end='2033-12-31',scope='consolidated'))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        info=prepare(root);ops=json.loads((root/info['plan']).read_bytes())['operations'];ledger=json.loads((root/info['ledger']).read_bytes())['obligations']
        items=[x for x in ledger if x['kind']=='balance_change_analysis' and x['account']==ACCOUNT]
        marked,clean=root/'marked.docx',root/'clean.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        result=verify(root,clean)
        self.assertEqual([(i['code'],i.get('kind')) for i in result['issues']],list(expected_issues))
        self.assertEqual(result['ok'],not bool(expected_issues))
        return root,items,[op for op in ops if op['obligation_id'] in {v['id'] for v in items}]

    def test_locked_rule_creates_a_proved_analysis_at_a_section_with_no_prior_account_paragraph(self):
        _,items,ops=self.job(current=4000)
        item,=items;op,=ops
        self.assertIn('60.00%',op['new']);self.assertIn('摊销',op['new']);self.assertIn('2034年9月',op['new'])
        self.assertIn('rule.md#text/323-323',op['evidence'])
        self.assertTrue(any('note.docx#docx/t/' in e for e in op['evidence']))
        self.assertEqual(op['old'],'发行人非流动资产构成如下。')
        self.assertEqual(self.job(existing=op['new'],current=4000)[2],[])

    def test_components_and_differences_keep_their_own_note_period(self):
        schedules=[
            ([['项目','期末余额','年初余额'],['预付项目','4000','10000'],['其中：终端维护','4000','10000'],
               ['合计','4000','10000']],('终端维护',)),
            ([['项目','期末余额','年初余额'],['一、原价合计','7000','12000'],['软件','7000','12000'],
               ['二、累计摊销额合计','3000','2000'],['软件','3000','2000'],
               ['三、账面价值合计','4000','10000'],['软件','4000','10000']],('原价','5,000.00元','累计摊销','1,000.00元'))]
        for schedule,words in schedules:
            for definition,conflict in (('2034年6月31日',True),('2034年9月30日',False)):
                with self.subTest(schedule=words,definition=definition):
                    root,items,ops=self.job(current=4000,composition=schedule,definition=definition)
                    text=ops[0]['new']
                    self.assertIn('60.00%',text)
                    self.assertTrue(all(word in text for word in words),text)
                    self.assertEqual(items[0]['composition_supported'],not conflict)
                    if conflict:
                        self.assertIn('2034年6月31日',text)
                        self.assertIn('构成',text)
                        self.assertIn('待核',text)
                        result=verify(root,root/'clean.docx')
                        self.assertEqual(next(p['disclosure'] for p in result['pending'] if p['id']==items[0]['id']),text)
                        self.assertIn(text,[p.text for p in Document(root/'clean.docx').paragraphs])
        _,items,ops=self.job(current=4000,definition='2034年6月31日')
        self.assertIn('本期摊销额6,000.00元',ops[0]['new'])
        self.assertTrue(items[0]['composition_supported'])
        self.assertNotIn('6月31日',ops[0]['new'])

    def test_amount_and_percentage_are_independent_of_unverified_reason_or_bases(self):
        for params in (dict(note_owner='合成担保集团有限公司'),dict(note_scope='母公司'),dict(note_tail='本表期末余额为2034年6月末。')):
            with self.subTest(params=params):
                _,items,ops=self.job(current=5000,**params)
                op,=ops
                self.assertIn('50.00%',op['new']);self.assertNotIn('摊销额',op['new'])
                self.assertFalse(any('note.docx#docx/t/' in e for e in op['evidence']))
        for params in (dict(rule='财务数据应以报表为准。'),dict(historical=15000),dict(current=7000.01)):
            with self.subTest(params=params):
                self.assertEqual(self.job(**params)[1],[])

    def test_exact_threshold_zero_and_year_end_comparators(self):
        for params,found in [(dict(current=7000),True),(dict(current=7000.01),False),(dict(current=6999.99),True),
                             (dict(current=7000,rule=RULE.replace('变化幅度30%以上','变化幅度超过30%')),False)]:
            with self.subTest(params=params):
                self.assertEqual(bool(self.job(**params)[2]),found)
        _,_,ops=self.job(opening=0,current=2500)
        self.assertIn('基数为零',ops[0]['new'])
        _,_,ops=self.job(current=4000,quarter='2034年12月末',annual=True)
        self.assertIn('2034年12月',ops[0]['new'])
        self.assertNotIn('2034年9月',ops[0]['new'])

    def test_only_the_proved_missing_claims_are_added(self):
        stated='截至2034年9月末，发行人长期待摊费用余额为0.40万元，较上年末下降0.60万元，降幅60.00%。'
        _,items,ops=self.job(current=4000,existing=stated)
        self.assertEqual(items[0]['already_printed'],['balance','delta','rate'])
        self.assertIn('本期摊销额',ops[0]['new'])
        self.assertNotIn('降幅',ops[0]['new'])
        for bad in (stated.replace('2034年9月末','2034年6月末'),stated.replace('发行人','担保人'),
                    stated.replace('较上年末','同比'),stated.replace('下降0.60万元','增加0.60万元').replace('降幅','增幅')):
            with self.subTest(bad=bad):
                expected=(('disclosure_unverified','narrative'),) if '2034年6月末' in bad else ()
                _,_,ops=self.job(current=4000,existing=bad,expected_issues=expected)
                self.assertIn('降幅为60.00%',ops[0]['new'])

    def test_rule_scope_threshold_and_source_controls(self):
        for case in (dict(formal_owner='合成担保集团有限公司'),dict(formal_scope='母公司'),
                     dict(rule=RULE+'本条不适用。'),dict(rule=RULE+'\n'+RULE.replace('30%','35%'))):
            with self.subTest(case=case):
                expected=(('no_verified_current_period_edits',None),) if any(k.startswith('formal_') for k in case) else ()
                self.assertEqual(self.job(current=4000,expected_issues=expected,**case)[1],[])
        for amount,expected in [(109999.99,False),(110000,True),(110000.01,True)]:
            with self.subTest(amount=amount):
                self.assertEqual(bool(self.job(current=amount,opening=amount)[1]),expected)
        self.assertFalse(self.job(current=110000,opening=110000,rule=RULE.replace('占总资产10%以上','占总资产超过10%'))[1])

    def test_ledger_and_delivered_document_are_rechecked(self):
        root,items,ops=self.job(current=4000)
        clean=root/'clean.docx'
        doc=Document(clean)
        for para in doc.paragraphs:
            if '60.00%' in para.text:
                para.text=para.text.replace('60.00%','26.00%')
        wrong=root/'wrong.docx';doc.save(wrong)
        self.assertFalse(verify(root,wrong)['ok'])
        ledger=root/'scratch/financial-obligations/ledger.json'
        raw=json.loads(ledger.read_bytes())
        next(x for x in raw['obligations'] if x['id']==items[0]['id'])['period']='2034-06-30'
        ledger.write_text(json.dumps(raw),encoding='utf-8')
        self.assertFalse(verify(root,clean)['ok'])

    def test_interim_and_annual_changes_require_two_separately_dated_statements(self):
        _,items,ops=self.job(current=4000,independent_annual=True)
        self.assertEqual({i['period'] for i in items},{'2033-12-31','2034-09-30'})
        texts={item['period']:item['expected'] for item in items}
        self.assertIn('60.00%',texts['2034-09-30'])
        self.assertIn('50.00%',texts['2033-12-31'])
        self.assertNotIn('摊销额',texts['2033-12-31'])

    def test_asset_analysis_under_a_guarantor_cannot_receive_an_issuer_supplement(self):
        from bondbuddy_file_authoring.direct_balance_change_disclosures import finance_anchors
        texts=[('发行人财务情况',1),('非流动资产结构分析',2),('（1）长期待摊费用',3),
               ('发行人长期待摊费用明细如下。',None),('担保人财务情况',1),('非流动资产结构分析',2),
               ('（1）长期待摊费用',3),('发行人长期待摊费用明细如下。',None)]
        blocks=[dict(index=i+1,text=t,heading_level=level) for i,(t,level) in enumerate(texts)]
        anchors=finance_anchors(blocks,ISSUER,{ACCOUNT})
        self.assertEqual([b['index'] for b,_ in anchors['非流动资产',ACCOUNT]],[4])

    def test_management_discussion_starts_a_peer_section_after_parent_and_pro_forma_statements(self):
        from bondbuddy_file_authoring.direct_balance_change_disclosures import finance_anchors
        texts=[('（二）母公司财务报表',2),('1、备考财务报表审计情况',1),
               ('五、管理层讨论与分析',1),('（一）资产结构与变动情况分析',2),('1、非流动资产结构分析',1),
               ('（1）长期待摊费用',1),('发行人长期待摊费用明细如下。',None)]
        blocks=[dict(index=i+1,text=t,heading_level=level) for i,(t,level) in enumerate(texts)]
        anchors=finance_anchors(blocks,ISSUER,{ACCOUNT})
        self.assertEqual([b['index'] for b,_ in anchors.get(('非流动资产',ACCOUNT),[])],[7])

    def test_instruction_in_another_locked_line_cancels_the_referenced_rule(self):
        opts='本次发行不适用上述第3.7.3条重大资产变动规则。'
        self.assertEqual(self.job(current=4000,rule=RULE+'\n'+opts)[1],[])

    def test_new_subject_in_same_sentence_cannot_supply_a_balance_change(self):
        previous='截至2034年9月末，发行人长期待摊费用余额为0.40万元，应收账款较上年末下降0.60万元，降幅60.00%。'
        _,items,operations=self.job(current=4000,existing=previous)
        self.assertEqual(items[0]['already_printed'],['balance'])
        self.assertIn('降幅为60.00%',operations[0]['new'])

    def test_accounting_bridge_and_business_cause_are_distinct_in_the_delivered_word(self):
        root,items,ops=self.job(current=4000)
        self.assertIn('本期摊销额',ops[0]['new'])
        self.assertIn('业务原因尚待核实',ops[0]['new'])
        self.assertTrue(items[0]['disclosed_gap'])
        statement='截至2034年9月末，发行人长期待摊费用减少，主要原因系本期租赁合同到期并终止履约。'
        _,items,ops=self.job(current=4000,existing=statement)
        self.assertFalse(items[0]['disclosed_gap'])
        self.assertNotIn('待核实',ops[0]['new'])
        self.assertNotIn('终止履约',ops[0]['new'])
        _,items,ops=self.job(current=4000,note_tail=statement)
        self.assertFalse(items[0]['disclosed_gap'])
        self.assertIn('终止履约',ops[0]['new'])
        self.assertNotIn('待核实',ops[0]['new'])
        for stale in (statement.replace('9月末','6月末'),statement.replace('发行人','担保人'),
                      statement.replace('减少','增加'),statement.replace('长期待摊费用','应收账款'),
                      statement.replace('本期租赁合同到期并终止履约','本期摊销额增加')):
            with self.subTest(stale=stale):
                _,items,ops=self.job(current=4000,note_tail=stale)
                self.assertTrue(items[0]['disclosed_gap'])
                self.assertIn('业务原因尚待核实',ops[0]['new'])

    def test_explicit_cause_amount_and_qualification_match_the_proved_change(self):
        lead='截至2034年9月末，发行人长期待摊费用减少'
        event='本期租赁合同到期并终止履约'
        cases=[('1元','',False),('1万元','',False),('6000元','（待核实）',False),
               ('6000元','（有待进一步核实）',False),('6,000.00元','',True),('0.60万元','',True)]
        for value,qualifier,allowed in cases:
            with self.subTest(value=value,qualifier=qualifier):
                source=lead+value+'，主要原因系'+event+qualifier+'。'
                root,items,ops=self.job(current=4000,note_tail=source)
                self.assertEqual(items[0]['business_reason_supported'],allowed)
                self.assertEqual(items[0]['disclosed_gap'],not allowed)
                body=next(p.text for p in Document(root/'clean.docx').paragraphs if '本期摊销额' in p.text)
                self.assertEqual(event in body,allowed)
                self.assertEqual('业务原因尚待核实' in body,not allowed)
