import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_balance_change_disclosures import RULE, digest, grid

ISSUER='合成清岑实业集团有限公司'
INTRO='发行人管理层结合公司本期合并财务报表，对财务状况和经营结果进行了如下分析：'


class EquityChanges(unittest.TestCase):
    def job(self,account='专项储备',opening=100,closing=140,rule=RULE,market='sse',
            proof=True,owner=ISSUER,formal_day='2037年9月末',note_owner=ISSUER,scope='合并',
            note_cause='',existing='',section='管理层讨论与分析',note_values=None,roll_values=None,roll_delta=None,
            nested_guarantor=False,roll_steps=False,roll_proof=True,roll_gross=None,
            conflicting_note_period=False,action_rows=None,income_group=None,note_calendar=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        old=Document()
        old.add_paragraph(ISSUER)
        old.add_paragraph('本募集说明书的财务数据均为合并口径。')
        old.add_heading('第五节 发行人财务情况',1)
        old.add_paragraph('表5-1 发行人合并资产负债表')
        old.add_paragraph('单位：元')
        grid(old,[['项目','2037年6月末','2036年末'],['货币资金','1200.00','1200.00'],
            ['资产总计','1200.00','1200.00'],['负债合计','40.00','40.00'],['所有者权益：','',''],
            [account,'80.00',f'{opening:.2f}'],['所有者权益合计','1160.00','1160.00']])
        if nested_guarantor:old.add_heading('三、担保人财务情况',2)
        old.add_heading(('1、' if nested_guarantor else '四、')+section,3 if nested_guarantor else 2)
        old.add_paragraph(INTRO)
        if existing:old.add_paragraph(existing)
        old.add_heading('（一）资产结构与变动情况分析',3)
        old.add_paragraph('发行人资产结构分析如下。')
        old.save(root/'base.docx')
        book=Workbook()
        sheet=book.active
        sheet.title=scope+'资产负债表'
        for row in [[sheet.title],['编制单位：'+owner,formal_day,'单位：元'],['项目','附注','期末余额','年初余额'],
                    ['货币资金','',1200,1200],['资产总计','',1200,1200],['负债合计','',40,40],['所有者权益：'],
                    [account,'五、（一）',closing,opening],['所有者权益合计','',1160,1160]]:sheet.append(row)
        if proof and roll_proof:
            begin,finish=roll_values or (opening,closing)
            roll=book.create_sheet('合并所有者权益变动表')
            rows=[[roll.title],['编制单位：'+owner,'2037年1-9月','单位：元'],
                        ['项目','2037年1-9月'],['','归属于母公司所有者权益','所有者权益合计'],['',account],
                        ['一、本年年初余额',begin,1160],['二、本年增减变动金额',finish-begin if roll_delta is None else roll_delta,0]]
            if action_rows is not None:
                rows.extend([[label,value,0] for label,value in action_rows])
            elif roll_steps:
                added,used=roll_gross or (max(finish-begin,0)+5,max(begin-finish,0)+5)
                rows.extend([['（一）专项储备提取和使用',finish-begin,0],['1.提取专项储备',added,0],['2.使用专项储备',used,0]])
            for row in [*rows,['三、本期期末余额',finish,1160]]:roll.append(row)
        if income_group:
            income=book.create_sheet('合并利润表')
            for row in ([income.title],['编制单位：'+owner,'2037年1-9月','单位：元'],['项目','本期金额','上期金额'],
                        ['六、其他综合收益的税后净额',closing-opening,10],['（一）'+income_group,closing-opening,10],
                        ['1.权益工具公允价值变动',closing-opening,10]):
                income.append(row)
        book.save(root/'current.xlsx')
        book.close()
        note=Document()
        note.add_paragraph(note_owner+'2037年1-9月财务报表附注')
        note.add_paragraph('五、合并财务报表项目附注')
        note.add_paragraph('金额单位为人民币元。')
        if note_calendar is not None:
            note.add_paragraph(note_calendar)
        elif conflicting_note_period:
            note.add_paragraph('资产负债表项目“期末”指2037年6月31日数据，利润表以及现金流量表项目“上期”指2036年1-6月，“本期”指2037年1-6月。')
        note.add_paragraph('（一）'+account)
        if proof:
            begin,finish=note_values or (opening,closing)
            add=max(finish-begin,0)+5
            take=max(begin-finish,0)+5
            if income_group:
                add,take=finish-begin,''
            name='设备安全费用'
            rows=[['项目','年初余额','本期增加','本期减少','期末余额']]
            if account=='其他综合收益':
                rows.extend([[label,begin,add,take,finish] for label in ('一、不能重分类进损益的其他综合收益','1.权益工具公允价值变动')])
            else:
                rows.extend([[label,begin,add,take,finish] for label in (name,'合计')])
            grid(note,rows)
        if note_cause:note.add_paragraph(note_cause)
        note.save(root/'note.docx')
        (root/'rule.md').write_text(rule,encoding='utf-8')
        previous=[dict(end='2037-06-30',scope='consolidated')]
        mats=[dict(path=file,role=role,sha256=digest(root/file)) for file,role in
              [('base.docx','historical'),('current.xlsx','financial'),('note.docx','notes')]]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=previous)
        decision=dict(input_hash='5'*64,baseline_path='base.docx',baseline_sha256=mats[0]['sha256'],materials=mats,
                 source_reporting_periods=previous,knowledge=[dict(local_path='rule.md',sha256=digest(root/'rule.md'))],
                 target=dict(market=market,offering='private',issuer_name=ISSUER,details=dict(
                     target_reporting_periods=[dict(end='2037-09-30',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(decision),encoding='utf-8')
        info=prepare(root)
        ops=json.loads((root/info['plan']).read_bytes())['operations']
        items=[x for x in json.loads((root/info['ledger']).read_bytes())['obligations']
               if x.get('kind')=='balance_change_analysis' and x['account']==account]
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        result=verify(root,clean)
        if items:self.assertTrue(result['ok'],result['issues'])
        texts=[p.text for p in Document(clean).paragraphs]
        return items,[o for o in ops if o['obligation_id'] in {i['id'] for i in items}],texts,result

    def test_equity_changes_appear_in_management_discussion_and_keep_trade_cause_open(self):
        for metric,member in [('专项储备','设备安全费用'),('其他综合收益','权益工具公允价值变动')]:
            with self.subTest(metric=metric):
                items,ops,lines,coverage=self.job(account=metric)
                item,=items
                op,=ops
                self.assertEqual(lines[lines.index(INTRO)+1],op['new'])
                self.assertIn('40.00%',op['new'])
                self.assertIn(member,op['new'])
                self.assertIn('业务原因尚待核实',op['new'])
                self.assertNotIn('占总',op['new'])
                self.assertTrue(any('note.docx#docx/t/' in e for e in item['evidence']))
                self.assertTrue(any('current.xlsx#xlsx/' in e and '%E5%8F%98%E5%8A%A8' in e for e in item['evidence']))
                self.assertTrue(any(x.get('id')==item['id'] and metric in x['disclosure'] for x in coverage['pending']))
                repeat=self.job(account=metric,existing=op['new'])
                self.assertEqual(repeat[1],[])
                self.assertEqual(repeat[2].count(op['new']),1)

    def test_only_the_supplied_magnitude_and_eligible_entity_apply_to_equity(self):
        for kw,eligible in [(dict(closing=130),True),(dict(closing=129.99),False),
               (dict(closing=130,rule=RULE.replace('变化幅度30%以上','变化幅度超过30%')),False),
               (dict(market='szse'),False),(dict(rule='无本期适用的规则。'),False),
               (dict(rule=RULE+'本次发行不适用第3.7.3条。'),False),(dict(owner='另一合成主体'),False),
               (dict(scope='母公司'),False),(dict(formal_day='2037年6月末'),False),
               (dict(section='担保人财务情况'),False),(dict(opening=900,closing=910),False)]:
            with self.subTest(kw=kw):
                self.assertEqual(bool(self.job(account='资本公积',**kw)[0]),eligible)
        for opening,clue in [(0,'基数为零'),(-100,'基数为负')]:
            with self.subTest(opening=opening):
                item=self.job(opening=opening,closing=10)[0][0]
                self.assertIn(clue,item['expected'])
                self.assertNotIn('%',item['expected'])

    def test_missing_composition_still_prints_the_verified_change_and_records_the_gap(self):
        for kwargs in (dict(proof=False),dict(note_owner='无关主体'),dict(note_values=(110,145)),
                       dict(roll_values=(100,150))):
            with self.subTest(kwargs=kwargs):
                items,_,_,coverage=self.job(**kwargs)
                item,=items
                self.assertIn('40.00%',item['expected'])
                self.assertFalse(item['composition_supported'])
                gap=next(x['disclosure'] for x in coverage['pending'] if x['id']==item['id'])
                for text in (item['expected'],gap):
                    self.assertIn('构成',text)
                    self.assertIn('待核',text)
                    self.assertNotIn('设备安全费用',text)
        cause='本期专项储备增加，主要原因系本期购置安全设备并完成验收。'
        item=self.job(note_cause=cause)[0][0]
        self.assertTrue(item['business_reason_supported'])
        self.assertIn('购置安全设备',item['expected'])

    def test_check_published_change_axis_and_distinguish_absent_from_conflicting_rollforward(self):
        for kwargs in (dict(roll_values=(100,150)),dict(roll_delta=987)):
            with self.subTest(kwargs=kwargs):
                item=self.job(**kwargs)[0][0]
                for text in (item['expected'],item['gap_summary']):
                    self.assertIn('不一致',text)
                    self.assertIn('待核',text)
                self.assertFalse(item['composition_supported'])
        item=self.job(roll_proof=False)[0][0]
        self.assertTrue(item['composition_supported'])
        self.assertIn('设备安全费用',item['expected'])
        item=self.job(roll_steps=True)[0][0]
        self.assertIn('提取专项储备',item['expected'])
        self.assertIn('使用专项储备',item['expected'])
        self.assertEqual(self.job(nested_guarantor=True)[0],[])

    def test_equal_net_movement_cannot_hide_conflicting_gross_movements(self):
        items,_,_,coverage=self.job(roll_steps=True,roll_gross=(95,55))
        item,=items
        self.assertFalse(item['composition_supported'])
        gap=next(x['disclosure'] for x in coverage['pending'] if x['id']==item['id'])
        for text in (item['expected'],gap):
            for claim in ('提取专项储备95.00元','使用专项储备55.00元','本期增加45.00元','本期减少5.00元','不一致','待核实'):
                self.assertIn(claim,text)
        self.assertTrue(any(x.endswith('/B9') for x in item['evidence']))
        self.assertTrue(any(x.endswith('/B10') for x in item['evidence']))

    def test_action_totals_do_not_date_the_use_and_each_direction_has_its_own_witness(self):
        group='（一）专项储备提取和使用'
        plus=('1.提取专项储备',45)
        minus=('2.使用专项储备',5)
        child='其中：设备安全费用'
        rule=RULE+'。保留相互冲突的值、版本、时点和来源。'
        cases=[
            ([(group,40),plus,minus],('提取专项储备45.00元','使用专项储备5.00元'),('本期增加45.00元','本期减少5.00元')),
            ([(group,40),plus],('提取专项储备45.00元',),('本期增加45.00元','本期减少5.00元')),
            ([(group,40),plus,(child,45),minus],('提取专项储备45.00元','使用专项储备5.00元','设备安全费用45.00元'),('本期减少5.00元',)),
            ([(group,40),plus,(child,45),minus,(child,5)],('提取专项储备45.00元','使用专项储备5.00元','设备安全费用45.00元','设备安全费用5.00元'),()),
            ([('（一）无关项目',40),plus,(child,45),minus,(child,5)],(),('本期增加45.00元','本期减少5.00元')),
            ([(group,40),('1.其他变动',45),('其中：提取专项储备',45),(child,45)],(),('本期增加45.00元','本期减少5.00元'))]
        for rows,dated,undated in cases:
            with self.subTest(rows=rows):
                items,_,lines,result=self.job(rule=rule,conflicting_note_period=True,action_rows=rows)
                item,=items
                text=item['expected']
                self.assertIn(text,lines)
                for phrase in dated:
                    self.assertIn(phrase,text)
                for phrase in undated:
                    self.assertIn(phrase,text)
                self.assertEqual('2037年1-6月' in text,bool(undated))
                if undated:
                    self.assertIn('设备安全费用',text)
                    self.assertIn('利润表以及现金流量表项目',text)
                    self.assertEqual(next(p['disclosure'] for p in result['pending'] if p['id']==item['id']),text)
                if not dated:
                    self.assertNotIn('提取专项储备45.00元',text)
                self.assertFalse(any('专项储备／合计／本期' in line for line in lines))
                self.assertFalse(any('专项储备／设备安全费用／本期' in line for line in lines))
                self.assertFalse(any('专项储备／设备安全费用／期末' in line for line in lines))

    def test_income_witness_needs_the_same_income_section_and_subgroup(self):
        opts=dict(account='其他综合收益',conflicting_note_period=True,rule=RULE+'。保留相互冲突的值、版本、时点和来源。')
        items,*_=self.job(**opts,income_group='不能重分类进损益的其他综合收益')
        text=items[0]['expected']
        self.assertIn('合并利润表列示权益工具公允价值变动40.00元',text)
        self.assertNotIn('2037年1-6月',text)
        items,*_=self.job(**opts,income_group='将重分类进损益的其他综合收益')
        self.assertNotIn('合并利润表列示',items[0]['expected'])
        self.assertIn('2037年1-6月',items[0]['expected'])

    def test_income_and_cashflow_dates_cannot_establish_an_equity_note_member(self):
        opts=dict(rule=RULE+'。保留相互冲突的值、版本、时点和来源。',roll_steps=True)
        statement='资产负债表项目“年初”指2037年1月1日，“期末”指2037年6月31日。'
        other='利润表以及现金流量表项目“上期”指2036年1-6月，“本期”指2037年1-6月。'
        current=other.replace('1-6','1-9')
        for flow in (other,current):
            with self.subTest(flow=flow):
                item,=self.job(**opts,note_calendar=statement+flow)[0]
                self.assertFalse(item['composition_supported'])
                self.assertIn('设备安全费用本期增加45.00元、本期减少5.00元',item['gap_summary'])
                self.assertIn('6月31日',item['expected'])
                self.assertIn('提取专项储备45.00元',item['expected'])
        valid=statement.replace('6月31日','9月30日')
        own='所有者权益变动表项目“本期”指2037年1-9月。'
        item,=self.job(**opts,note_calendar=valid+other+own)[0]
        self.assertTrue(item['composition_supported'])
        self.assertNotIn('6月31日',item['expected'])
        item,=self.job(**opts,note_calendar=valid.replace('1月1日','4月1日')+current+own)[0]
        self.assertFalse(item['composition_supported'])
        self.assertIn('待核实',item['gap_summary'])
        group='（一）专项储备提取和使用'
        rows=[(group,40),('1.提取专项储备',45),('其中：设备安全费用',45),('2.使用专项储备',5),('其中：设备安全费用',5)]
        item,=self.job(**opts,note_calendar=statement+current,action_rows=rows)[0]
        self.assertTrue(item['composition_supported'])
        self.assertNotIn('6月31日',item['expected'])
