import hashlib
import json
import unittest
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
import test_direct_component_share as fixtures
from test_direct_component_share import grid,ISSUER


class PayableComponents(unittest.TestCase):
    setUp=fixtures.ComponentShare.setUp

    def job(self,*,old_amount='16',old_delta='4',basis='长期应付款',special='90000',
            note_scope='合并',old_scope='合并',close='240000',book_close='330000',wrong_name=False,extra=False,
            intro_party='',history_row='9',calendar='',equal_periods=False,
            note_issuer=ISSUER,book_issuer=ISSUER,book_open='270000',detail_title='长期应付款按性质列示',
            first_detail_close='70000'):
        baseline=Document()
        baseline.add_paragraph(ISSUER)
        order=['2036年6月末','2035年末','2034年末']
        baseline.add_paragraph('表1-1 发行人最近两年及一期末'+old_scope+'资产负债表')
        baseline.add_paragraph('单位：万元')
        grid(baseline,[['项目',*order],['长期应付款','25','27','15']])
        baseline.add_paragraph('表1-2 发行人最近两年及一期末长期应付款分类情况')
        baseline.add_paragraph('单位：万元')
        grid(baseline,[['项目',*order],['长期应付款','16','20','10'],['专项应付款','9','7','5'],['合计','25','27','15']])
        self.old=('报告期内，发行人长期应付款主要为'+intro_party+'融资租赁等款项。最近两年及一期末，发行人'+basis+
            '分别为10万元、20万元和'+old_amount+'万元。2035年末，发行人长期应付款较2034年增加10万元，增幅为100%。'
            '2036年6月末，发行人长期应付款较2035年末降低'+old_delta+'万元，降幅为20%，主要系甲方有限公司和乙方有限公司融资租赁减少所致。')
        if extra:
            self.old+='2036年6月末，发行人已质押债券为9万元，占长期应付款比例为9%。'
        anchor=baseline.add_paragraph(self.old)
        self.loc='docx/p/'+str(list(baseline.element.body).index(anchor._p))
        baseline.add_paragraph('表1-3 发行人最近两年及一期末长期应付款情况')
        baseline.add_paragraph('单位：万元')
        grid(baseline,[['项目',*order],['甲方有限公司固定资产融资租赁',history_row,'11','4'],['乙方有限公司融资租赁','7','9','6'],['合计','16','20','10']])
        note=Document()
        note.add_paragraph(note_issuer+'2036年1-9月财务报表附注')
        note.add_paragraph('五、'+note_scope+'财务报表主要项目注释')
        note.add_paragraph(calendar+'金额单位为人民币元。')
        note.add_paragraph('（一）长期应付款')
        total='270000' if equal_periods else '330000'
        if equal_periods:
            close,special='200000','70000'
            if book_close=='330000':
                book_close=total
        self.summary=grid(note,[['项目','期末余额','年初余额'],['长期应付款',close,'200000'],['专项应付款',special,'70000'],['合计',total,'270000']])
        note.add_paragraph('1、长期应付款')
        note.add_paragraph(detail_title)
        head=['项目','期末余额','年初余额']
        first_detail=[] if first_detail_close is None else [
            ['丙方有限公司融资租赁' if wrong_name else '甲方有限公司融资租赁',first_detail_close,'110000']]
        self.detail=grid(note,[head,*first_detail])
        self.last=grid(note,[head,['乙方有限公司融资租赁','130000' if equal_periods else '170000','90000'],['合计','200000' if equal_periods else '240000','200000']])
        book=Workbook()
        sheet=book.active
        sheet.title='合并资产负债表'
        for row in [['合并资产负债表'],['编制单位：'+book_issuer,'2036年9月末','单位：元'],['项目','期末余额','年初余额'],['长期应付款',book_close,book_open]]:
            sheet.append(row)
        materials=[]
        for file,role,obj in [('base.docx','historical',baseline),('notes.docx','notes',note),('book.xlsx','interimFinancial',book)]:
            path=self.root/file
            obj.save(path)
            materials.append(dict(path=file,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(scope='consolidated',end=x) for x in ('2034-12-31','2035-12-31','2036-06-30')]
        materials[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        after=[*before[:2],dict(scope='consolidated',end='2036-09-30')]
        data=dict(input_hash='5'*64,baseline_path='base.docx',baseline_sha256=materials[0]['sha256'],materials=materials,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=after)))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(self.root)
        self.items=json.loads((self.root/paths['ledger']).read_bytes())['obligations']
        self.plan=json.loads((self.root/paths['plan']).read_bytes())['operations']
        return [i for i in self.items if i.get('payable_component')]

    def test_subaccount_and_each_named_lease_follow_their_own_direction(self):
        i,=self.job()
        text=i['suggested_insert']
        self.assertIn('不含专项应付款',text)
        self.assertIn('24万元',text)
        self.assertIn('增加4万元',text)
        self.assertIn('增幅为20%',text)
        self.assertIn('甲方有限公司融资租赁余额为7万元',text)
        self.assertIn('乙方有限公司融资租赁余额为17万元',text)
        self.assertNotIn('减少所致',text)
        self.assertFalse(any(j.get('business_questions') for j in self.items if j['location']==self.loc))
        for n,r in [(self.summary,1),(self.summary,2),(self.detail,1),(self.last,1),(self.last,2)]:
            self.assertIn(f'notes.docx#docx/t/{n}/{r}/1',i['evidence'])
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.plan)
        result=verify(self.root,'clean.docx')
        self.assertFalse(any(x.get('id')==i['id'] for x in result['issues']),result['issues'])

    def test_incomplete_party_mapping_keeps_verified_component_and_other_claims(self):
        i,=self.job(wrong_name=True,extra=True)
        self.assertIn('24万元',i['suggested_insert'])
        self.assertNotIn('甲方有限公司融资租赁余额为7万元',i['suggested_insert'])
        self.assertTrue(i['documentary_gaps'])
        self.assertTrue(any(j.get('business_questions') for j in self.items if j['location']==self.loc))

    def test_reconciled_long_term_payable_total_does_not_date_lease_components_or_changes(self):
        item,=self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
        text=item['suggested_insert']
        for term in ('330,000.00元','6月31日','7万元','17万元','待核'):
            self.assertIn(term,text)
        self.assertIn('上述融资租赁明细的余额、占比和变动在2036年9月30日的归属待核实',text)

    def test_two_distinct_principal_dates_and_cross_footed_details_identify_only_the_ordinary_subaccount(self):
        item,=self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
        text=item['suggested_insert']
        self.assertIn('2036年9月30日',text)
        self.assertIn('分项（不含专项应付款）余额为24万元，较年初增加4万元，增幅为20%',text)
        self.assertNotIn('上述分项余额、占比和变动',text)
        self.assertIn('融资租赁明细',text)
        self.assertIn('待核实',text)
        for loc in (f'notes.docx#docx/t/{self.summary}/1/1',f'notes.docx#docx/t/{self.summary}/1/2',
                    f'notes.docx#docx/t/{self.last}/2/1',f'notes.docx#docx/t/{self.last}/2/2'):
            self.assertIn(loc,item['evidence'])
        self.assertTrue(any(ref.startswith('book.xlsx#xlsx/') for ref in item['evidence']))
        from bondbuddy_file_authoring import direct_obligations as ob
        from bondbuddy_file_authoring.direct_note_period_limits import source_columns,independent_source
        from dataclasses import replace
        data=ob.load(self.root/'input.json')
        builder,applicable,*_=ob.classify_locked_inputs(self.root,data)
        self.assertTrue(applicable)
        facts=builder.facts
        day='2036-09-30'
        fields=source_columns(facts.component_shares,day)
        def field(table,row):
            return fields[f'notes.docx#docx/t/{table}/{row}/1']
        ordinary,subtotal=field(self.summary,1),field(self.last,2)
        for f in (ordinary,subtotal,field(self.summary,3)):
            self.assertTrue(independent_source(facts,f,day))
        for f in (field(self.detail,1),field(self.last,1),field(self.summary,2),
                  replace(ordinary,refs=field(self.last,1).refs),replace(ordinary,refs=subtotal.refs),
                  replace(ordinary,unit='万元'),replace(ordinary,value=field(self.summary,3).value)):
            self.assertIsNone(independent_source(facts,f,day))
        op=dict(kind='insert_after',old=item['old'],new=text,location=item['location'],obligation_id=item['id'],evidence=item['evidence'])
        other=[o for o in self.plan if o['obligation_id']!=item['id']]
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',other+[op])
        (self.root/'decisions.json').write_text(json.dumps(dict(operations=[op])),encoding='utf-8')
        result=verify(self.root,'clean.docx','decisions.json')
        self.assertFalse(any(x.get('id')==item['id'] for x in result['issues']),result['issues'])
        same,=self.job(calendar='资产负债表项目“期末”指2036年6月31日。',equal_periods=True)
        self.assertIn('上述分项余额、占比和变动',same['suggested_insert'])

    def test_no_borrowing_primary_statement_or_other_scope_for_component(self):
        for change in (dict(note_scope='母公司'),dict(old_scope='母公司'),dict(old_delta='3'),dict(old_amount='25'),
                       dict(basis='专项应付款'),dict(special='40000'),dict(close='330000'),dict(book_close='240000'),
                       dict(note_issuer='另一家企业有限公司'),dict(book_issuer='另一家企业有限公司'),
                       dict(book_open=''),dict(book_open='260000'),dict(detail_title='长期应付款按性质列示（部分）'),
                       dict(calendar='资产负债表项目“期末”指2036年6月30日。')):
            with self.subTest(change=change):
                self.assertEqual(self.job(**change),[])

    def test_calendar_warning_uses_the_same_physical_classification_total_as_the_dated_narrative(self):
        from bondbuddy_file_authoring import direct_obligations as ob,direct_note_period_limits as limits
        day='2036-09-30'
        calendar='资产负债表项目“期末”指2036年6月31日。'
        for close,confirmed in [(330000,True),(330000.000001,True),(330000.01,False)]:
            with self.subTest(close=close):
                matches=self.job(calendar=calendar,book_close=close)
                self.assertEqual(bool(matches),confirmed)
                builder,*_=ob.classify_locked_inputs(self.root,ob.load(self.root/'input.json'))
                fields=limits.source_columns(builder.facts.component_shares,day)
                ref=f'notes.docx#docx/t/{self.summary}/3/1'
                total=fields[ref]
                self.assertEqual(bool(limits.independent_source(builder.facts,total,day)),confirmed)
                if confirmed:
                    self.assertIn('期末列示总额330,000.00元',matches[0]['suggested_insert'])
                    builder.knowledge=[dict(text='保留相互冲突的值、版本、时点和来源。',source='rule.md')]
                    limits.bind(builder,list(builder.facts.component_shares.blocks.values()))
                    warning,=[i for i in builder.obligations if i['location']==self.loc and i['reason']==limits.REASON]
                    self.assertNotIn(ref,warning['evidence'])
                    self.assertNotIn(limits.field_text(total),warning['expected'])
                    self.assertIn('的归属仍待核实',warning['expected'])
                    self.assertIn(limits.field_text(fields[f'notes.docx#docx/t/{self.summary}/2/1']),warning['expected'])

    def test_fractional_fen_cannot_bind_a_classification_total_without_both_reconciled_schedules(self):
        from bondbuddy_file_authoring import direct_obligations as ob,direct_note_period_limits as limits
        day='2036-09-30'
        for change in (dict(book_open=''),dict(book_open='270000.01'),dict(note_issuer='另一家企业有限公司'),
                       dict(book_issuer='另一家企业有限公司'),dict(note_scope='母公司'),dict(first_detail_close=None),
                       dict(first_detail_close=''),dict(detail_title='长期应付款按性质列示（部分）'),
                       dict(equal_periods=True,book_close=270000.000001)):
            with self.subTest(change=change):
                options=dict(calendar='资产负债表项目“期末”指2036年6月31日。',book_close=330000.000001)
                options.update(change)
                self.job(**options)
                builder,*_=ob.classify_locked_inputs(self.root,ob.load(self.root/'input.json'))
                fields=limits.source_columns(builder.facts.component_shares,day)
                for f in fields.values():
                    if f.topic=='长期应付款':
                        self.assertIsNone(limits.independent_source(builder.facts,f,day))

    def test_grouped_monetary_figures_stay_inside_their_clause(self):
        from bondbuddy_file_authoring.direct_payable_components import original
        self.job()
        text=self.old.replace('增加10万元','增加10,000万元').replace('降低4万元','降低4,030.02万元')
        claim=original(text,ISSUER)
        self.assertIsNotNone(claim)
        self.assertEqual(claim[1][1]['amount']['value'],'4,030.02')

    def test_named_composition_uses_measured_share_and_keeps_unrelated_scope_questions(self):
        i,=self.job(intro_party='甲方有限公司')
        self.assertIn('占该分项余额的29.17%',i['suggested_insert'])
        self.assertFalse(any(j.get('business_questions') for j in self.items if j['location']==self.loc))
        i,=self.job(intro_party='甲方有限公司',history_row='18')
        self.assertIn('24万元',i['suggested_insert'])
        self.assertTrue(i['documentary_gaps'])
