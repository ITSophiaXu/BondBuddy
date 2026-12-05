import hashlib
import json
import unittest
from datetime import date

from docx import Document
from openpyxl import load_workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
import test_direct_relationship_disclosures as relationship_fixture
from test_direct_relationship_disclosures import ISSUER, RULES, grid


OLD = '合成市松湖置业发展有限公司'
CURRENT = '合成市松湖房地产开发有限公司'
BOND = '合成远石甲债'
AP = '合成市峻岭水务有限公司'
TRADE = '报告期内，发行人与关联方交易活动明细如下表：'
INVEST = '截至2030年6月末，发行人参股公司基本情况如下：'
PERFORMANCE = f'截至本募集说明书签署日，“{BOND}”尚未到期，在债券存续期内按时付息。'


class Coverage(unittest.TestCase):
    base = relationship_fixture.IssuerRelationshipDisclosure.job

    def job(self, *, other_owner=False, period='2030年6月31日', wrong_payment=False, missing_payment=False,
            withdrawn='', other_relation=False, branch='合并', unclear_identity=False, disputed_payment_date=False,
            old_company=OLD, add_cousin=False, simulated=False, other_interest_field=False, register=None, subsidiary=False,
            extra_interest=False, match_extra=True):
        codes=('P00175','P00206','P00219')
        rules=RULES+'\n字段/材料：`outstanding_bonds`。\n'+ '\n'.join(
            f'- [sse-application-2023 / {v}](../../verification/sources/sse-application-2023.md#{v.lower()})' for v in codes)
        root,_,_=self.base(rules=rules)
        doc=Document(root/'base.docx')
        anchor=next(p for p in doc.paragraphs if p.text.startswith('四、发行人股权'))
        for line in ('（二）发行人参股公司情况', INVEST,'表4-1 截至2030年6月末发行人参股公司情况','单位：万元、%'):
            anchor.insert_paragraph_before(line)
        roster=[['序号','企业名称','主要经营地','持股比例'],['1',old_company,'合成市','30%'],['2',AP,'合成市','18%']]
        if add_cousin:
            roster.append(['3','合成市松湖实业有限公司','合成市','14%'])
        grid(doc,roster)
        anchor._p.addprevious(doc.tables[-1]._tbl)
        boundary=next(p for p in doc.paragraphs if p.text.startswith('第七节'))
        if subsidiary:
            grid(doc,[['合成产业','指','合成市产业控股有限公司']])
            boundary._p.addprevious(doc.tables[-1]._tbl)
        boundary.insert_paragraph_before('最近两年及一期末，发行人长期股权投资增加，主要系对'+CURRENT+'的投资增加所致。')
        for line in ('第六节 发行人及本期债券的资信情况','三、发行人报告期内债券偿还情况',
                     '表6-1 发行人'+('及其子公司' if subsidiary else '')+'已发行公司债券情况','单位：万元、%'):
            boundary.insert_paragraph_before(line)
        grid(doc,[['债券名称','发行人','债券期限','发行规模','票面利率','截至本募集说明书签署日偿还情况'],
                  [BOND,'其他公司' if other_owner else '合成产业' if subsidiary else ISSUER,'2029/5/1-2034/5/1','50','3','尚未到期']])
        boundary._p.addprevious(doc.tables[-1]._tbl)
        boundary.insert_paragraph_before(PERFORMANCE)
        other_bond='合成清泉乙债'
        if extra_interest and match_extra:
            for line in ('表6-2 发行人已发行企业债券情况','单位：万元、%'):
                boundary.insert_paragraph_before(line)
            grid(doc,[['债券名称','发行人','债券期限','发行规模','票面利率','截至本募集说明书签署日偿还情况'],
                      [other_bond,ISSUER,'2029/3/8-2033/3/8','12','2','尚未到期']])
            boundary._p.addprevious(doc.tables[-1]._tbl)
            boundary.insert_paragraph_before(f'该债券在存续期内按期付息。')
        doc.save(root/'base.docx')
        note=Document(root/'notes.docx')
        note.add_paragraph('六、'+branch+'财务报表主要项目注释')
        note.add_paragraph(f'金额单位为人民币元，“期末”指{period}。')
        note.add_paragraph('（一）长期股权投资')
        note.add_paragraph('2、对'+('其他' if other_relation else '联营')+'企业投资明细')
        grid(note,[['被投资单位','年初余额','权益法下确认的投资损益'],[AP,'135','5'],[CURRENT,'240','30']])
        note.add_paragraph('接上表：')
        grid(note,[['被投资单位','其他权益变动','期末余额'],[AP,'','140'],[CURRENT,'10','280']])
        if unclear_identity:
            note.add_paragraph('上述联营企业投资明细已撤回。')
        note.add_paragraph('（二）应付账款')
        if simulated:
            note.add_paragraph('本节数据均为预测数据。')
        note.add_paragraph('2、账龄超过1年的重要应付账款')
        grid(note,[['债权单位名称','期末余额','账龄','未偿还或结转的原因'],
                   [AP,'12,345.65','1年以内、1-2年','尚未结算'],['合成其他工程有限公司','200','2-3年','待验收'],['合计','12,545.65','','']])
        if withdrawn=='payables':
            note.add_paragraph('上述应付账款明细已经作废。')
        note.add_paragraph('（三）应付债券')
        note.add_paragraph('应付债券的增减变动')
        open_rows=[[BOND,'500000','2029-5-1','2029/5/1-2034/5/1','500000','499000']]
        if extra_interest:
            open_rows.append([other_bond,'120000','2029-3-8','2029/3/8-2033/3/8','120000','118500'])
        grid(note,[['债券名称','面值','发行日期','债券期限','发行金额','年初余额（含一年内到期）'],*open_rows,
                   ['合计','620000' if extra_interest else '500000','','','620000' if extra_interest else '500000',
                    '617500' if extra_interest else '499000']])
        note.add_paragraph('接上表：（续）')
        end='7650' if wrong_payment else '7000' if missing_payment else '4500'
        interest_rows=[[BOND,'2000','5000','' if missing_payment else '2500',end]]
        if extra_interest:
            interest_rows.append([other_bond,'200','810','670','340'])
        grid(note,[['债券名称','年初应付利息','本期应计利息','本期拟付利息' if other_interest_field else '本期已付利息','期末应付利息'],
                   *interest_rows,['合计','2200','5810','3170','4840'] if extra_interest else ['合计',*interest_rows[0][1:]]])
        if withdrawn=='interest':
            note.add_paragraph('上表债券实付利息明细已经撤回。')
        if disputed_payment_date:
            note.add_paragraph('下期计划支付利息，预计不发生延期。')
        if register is not None:
            note.add_paragraph('七、其他补充披露')
            title=register.get('title','2030年1-9月债券付息台账（覆盖全部到期应付及实际划款）')
            caption=register.get('issuer',ISSUER)+title
            rows=[['债券名称','合同付息日','实际划款日','应付利息（元）','实付利息（元）','发行主体'],
                  [register.get('name',BOND),'2030年5月1日',register.get('date','2030年4月30日'),
                   '2500',register.get('paid','2500'),register.get('row_owner',ISSUER)]]
            if register.get('owner_column') is False:
                rows=[row[:-1] for row in rows]
            if register.get('xlsx'):
                book=load_workbook(root/'formal.xlsx')
                sheet=book.create_sheet('债券付息台账')
                sheet.append([caption])
                rows[1][1:3]=[date(2030,5,1),date(2030,5,2)]
                for row in rows:
                    sheet.append(row)
                book.save(root/'formal.xlsx')
                book.close()
            else:
                if register.get('scenario'):
                    note.add_paragraph('以下为模拟示例。')
                note.add_paragraph(caption)
                grid(note,rows)
                if register.get('withdraw'):
                    note.add_paragraph('上述债券付息台账已撤回，须重新核对。')
        note.save(root/'notes.docx')
        manifest=json.loads((root/'input.json').read_bytes())
        if register and 'second' in register:
            other=register['second']
            book=load_workbook(root/'formal.xlsx')
            sheet=book.create_sheet('独立付息记录')
            sheet.append([ISSUER+other.get('window','2030年1-9月')+'债券付息台账（覆盖全部到期应付及实际划款）'])
            sheet.append(['债券名称','合同付息日','实际划款日','应付利息（元）','实付利息（元）','发行主体'])
            sheet.append([other.get('name',BOND),'2030年5月1日',other.get('date','2030年4月30日'),
                          '2500',other.get('paid','1950'),other.get('owner',ISSUER)])
            if other.get('withdraw'):
                sheet.append(['上述债券付息台账已撤回。'])
            book.save(root/'formal.xlsx')
            book.close()
        if register and register.get('amendment'):
            extra=Document()
            if register.get('amendment_section'):
                extra.add_paragraph(register['amendment_section'])
            extra.add_paragraph(register.get('amendment_issuer',ISSUER)+register['amendment']+
                                '债券付息台账（覆盖全部到期应付及实际划款）'+
                                register.get('amendment_tail','已撤回。'))
            extra.save(root/'amendment.docx')
            manifest['materials'].append({'path':'amendment.docx','role':'other'})
        for m in manifest['materials']:
            m['sha256']=hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
        manifest['baseline_sha256']=manifest['materials'][0]['sha256']
        (root/'input.json').write_text(json.dumps(manifest),encoding='utf-8')
        bundle=prepare(root)
        items=json.loads((root/bundle['ledger']).read_bytes())['obligations']
        ops=json.loads((root/bundle['plan']).read_bytes())['operations']
        return root, {i['reason']:i for i in items},ops

    def test_printed_interest_total_is_visible_across_groups_and_distinguishes_unmatched_instruments(self):
        for matched in (True,False):
            root,_,ops=self.job(extra_interest=True,match_extra=matched)
            apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
            checked=verify(root,root/'clean.docx')
            self.assertTrue(checked['ok'],checked['issues'])
            paragraphs=[p.text for p in Document(root/'clean.docx').paragraphs]
            row,=[p for p in paragraphs if '本期已付利息' in p and '3,170.00元' in p]
            self.assertIn('附注',row)
            self.assertIn('合计',row)
            self.assertIn(row,[p.get('disclosure') for p in checked['pending']])
            self.assertEqual('未匹配' in row,not matched)
            if not matched:
                self.assertIn('2,500.00元',row)
                self.assertIn('670.00元',row)
            self.assertNotIn('已按期兑付',row)

    def test_reverse_source_disclosures_are_readable_beside_history_and_in_summary(self):
        root,items,ops=self.job(disputed_payment_date=True)
        cases=(('source_related_payable',TRADE,[AP,'12,345.65元','1年以内、1-2年','尚未结算','时点']),
               ('investee_register_identity',INVEST,[OLD,CURRENT,'联营','280.00元','其他权益变动10.00元','待核']),
               ('bond_interest_settlement',PERFORMANCE,[BOND,'本期已付利息','2,500.00元','付息日','待核']))
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        checked=verify(root,clean)
        self.assertTrue(checked['ok'],checked['issues'])
        gap={x['id']:x.get('disclosure') for x in checked['pending']}
        lines=[p.text for p in Document(clean).paragraphs]
        for reason,anchor,words in cases:
            self.assertIn(reason,items)
            item=items[reason]
            self.assertEqual(item['old'],anchor)
            self.assertIn(item['expected'],lines[lines.index(anchor)+1:lines.index(anchor)+6])
            self.assertEqual(gap[item['id']],item['expected'])
            for word in words:
                self.assertIn(word,item['expected'])

    def test_proofs_stay_in_account_entity_and_actual_period(self):
        for options,absent in (({'wrong_payment':True},'bond_interest_settlement'),
                               ({'other_owner':True},'bond_interest_settlement'),
                               ({'withdrawn':'interest'},'bond_interest_settlement'),
                               ({'withdrawn':'payables'},'source_related_payable'),
                               ({'simulated':True},'source_related_payable'),
                               ({'other_interest_field':True},'bond_interest_settlement'),
                               ({'add_cousin':True},'investee_register_identity'),
                               ({'old_company':'合成市原野通信有限公司'},'investee_register_identity'),
                               ({'other_relation':True},'source_related_payable'),
                               ({'unclear_identity':True},'investee_register_identity'),
                               ({'branch':'母公司'},'investee_register_identity')):
            with self.subTest(options=options):
                self.assertNotIn(absent,self.job(**options)[1])

    def test_blank_paid_amount_keeps_the_named_coupon_open_without_printing_a_zero_payment(self):
        item=self.job(missing_payment=True)[1]['bond_interest_settlement']
        self.assertTrue(item['disclosed_gap'])
        self.assertIn('本期应计利息5,000.00元，实付栏为空白',item['gap_summary'])
        self.assertIn(BOND,item['gap_summary'])
        self.assertNotIn('实付栏列示0.00元',item['gap_summary'])

    def test_explicit_balance_date_qualifies_the_subset_and_keeps_full_account_open(self):
        _,items,_=self.job(period='2030年9月30日')
        text=items['source_related_payable']['expected']
        self.assertIn('截至2030-09-30的表列余额',text)
        self.assertIn('全户余额及账龄分项待核实',text)

    def test_complete_reconciled_coupon_schedule_proves_recorded_timeliness_or_delay(self):
        for day,stamp,result in [('2030年4月30日','2030-04-30','按期'),('2030年5月2日','2030-05-02','迟于合同付息日')]:
            with self.subTest(day=day):
                entry=self.job(register={'date':day})[1]['bond_interest_settlement']
                self.assertFalse(entry['disclosed_gap'])
                self.assertIn('2030-05-01',entry['expected'])
                self.assertIn(stamp,entry['expected'])
                self.assertIn(result,entry['expected'])
        for record in ({'withdraw':True},{'paid':'2100'},{'name':'同城乙债'},{'issuer':'合成其他公司'},
                       {'row_owner':'合成另一家公司'},{'scenario':True},
                       {'amendment':'2030年1-9月'},
                       {'title':'2030年7-9月债券付息台账（覆盖全部到期应付及实际划款）'},
                       {'title':'2030年1-9月债券付息台账（预测）'}):
            with self.subTest(record=record):
                self.assertTrue(self.job(register=record)[1]['bond_interest_settlement']['disclosed_gap'])

    def test_conflicting_complete_registers_do_not_certify_an_instrument_as_paid_on_time(self):
        for second in ({'paid':'1950'}, {'paid':'2500','date':'2030年5月4日'}):
            root,items,ops=self.job(register={'second':second})
            item=items['bond_interest_settlement']
            self.assertTrue(item['disclosed_gap'])
            text=item['gap_summary']
            self.assertIn('不一致',text)
            self.assertIn(BOND,text)
            self.assertNotIn('，按期）',text)
            for value in (('2,500.00','1,950.00') if second['paid']=='1950' else ('2030-04-30','2030-05-04')):
                self.assertIn(value,text)
            self.assertTrue(any(ref.startswith('formal.xlsx#xlsx/') for ref in item['evidence']))
            self.assertTrue(any(ref.startswith('notes.docx#docx/t/') for ref in item['evidence']))
            apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
            check=verify(root,root/'clean.docx')
            self.assertTrue(check['ok'],check['issues'])
            self.assertIn(text,[p.get('disclosure') for p in check['pending']])
        for second in ({'paid':'2500'}, {'withdraw':True}, {'owner':'合成另一家公司'},
                       {'window':'2030年1-6月'}, {'name':'合成无关乙债'}):
            with self.subTest(second=second):
                _,items,_=self.job(register={'second':second})
                self.assertFalse(items['bond_interest_settlement']['disclosed_gap'])

    def test_native_spreadsheet_dates_are_compared_per_coupon(self):
        item=self.job(register={'xlsx':True,'amendment':'2029年1-9月'})[1]['bond_interest_settlement']
        self.assertFalse(item['disclosed_gap'])
        self.assertIn('2030-05-02，迟于合同付息日',item['expected'])
        self.assertTrue(any('#xlsx/' in ref for ref in item['evidence']))

    def test_partial_and_zero_paid_registers_keep_the_cash_observed_for_the_named_bond(self):
        for paid,day in [('1950','2030年5月1日'),('0','')]:
            with self.subTest(paid=paid):
                item=self.job(register={'paid':paid,'date':day})[1]['bond_interest_settlement']
                self.assertTrue(item['disclosed_gap'])
                disclosure=item['gap_summary']
                for token in (BOND,'应付2,500.00元',f'实付{int(paid):,.2f}元','足额付息待核实'):
                    self.assertIn(token,disclosure)
                self.assertNotIn('，按期）',disclosure)
                if not day:
                    self.assertIn('实际划款日未列示',disclosure)
        item=self.job(register={'second':{'paid':'0','date':''}})[1]['bond_interest_settlement']
        self.assertIn('实付0.00元，实际划款日未列示',item['gap_summary'])
        self.assertTrue(all(isinstance(ref,str) for ref in item['evidence']))

    def test_group_register_needs_an_explicit_subsidiary_issuer(self):
        unknown=self.job(subsidiary=True, register={'owner_column':False})[1]['bond_interest_settlement']
        self.assertTrue(unknown['disclosed_gap'])
        owned=self.job(subsidiary=True, register={'row_owner':'合成市产业控股有限公司'})[1]['bond_interest_settlement']
        self.assertFalse(owned['disclosed_gap'])
        sub='合成市产业控股有限公司'
        own_schedule=self.job(subsidiary=True,register={'issuer':sub,'owner_column':False,
            'amendment':'2030年1-9月'})[1]['bond_interest_settlement']
        self.assertFalse(own_schedule['disclosed_gap'])
        for record in ({'issuer':sub,'row_owner':ISSUER},{'row_owner':''},
                       {'row_owner':sub,'issuer':'合成其他公司'}):
            with self.subTest(record=record):
                self.assertTrue(self.job(subsidiary=True,register=record)[1]['bond_interest_settlement']['disclosed_gap'])

    def test_external_amendment_bound_to_the_actual_named_register_and_security(self):
        examples=(('已撤回，须重新核对。',True),('已经作废，另行更正。',True),
                  ('因银行付款回单重复，已经作废，待重编。',True),
                  ('中“'+BOND+'”的记录已撤回，须重新核对。',True),
                  ('未撤回，仍然有效。',False),('如债券实付数有误则撤回，须重新核对。',False),
                  ('中“合成乙债”的记录已撤回，须重新核对。',False))
        for tail,gap in examples:
            with self.subTest(tail=tail):
                docs={'amendment':'2030年1-9月','amendment_tail':tail}
                entry=self.job(register=docs)[1]['bond_interest_settlement']
                self.assertEqual(entry['disclosed_gap'],gap)
        for amendment in ({'amendment_issuer':'合成其他公司'},{'amendment_section':'本节为模拟示例。'}):
            with self.subTest(amendment=amendment):
                entry=self.job(register={'amendment':'2030年1-9月',**amendment})[1]['bond_interest_settlement']
                self.assertFalse(entry['disclosed_gap'])
