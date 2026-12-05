import hashlib
import json
import unittest
from copy import deepcopy
from pathlib import Path
from docx import Document
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from test_direct_component_share import grid
import test_direct_financial_ratio_schedules as ratio_fixtures


class IssuanceBasis(unittest.TestCase):
    def fixture(self,*,scope='合并',rule=True,other_day=False,extra_note='',old_asset='40.00',xref_after='4.00',
                issuer_text='发行人',unit='万元',second_axis='发行后',xref_day='2038年6月末',terms_role=None,
                before_table='',after_boundary='',list_prefix=''):
        ratio_fixtures.RollingRatioSchedules.job(self)
        root=self.root
        data=json.loads((root/'input.json').read_bytes());d=Document(root/'base.docx')
        p=d.add_paragraph('本期债券如能成功发行且按上述计划运用募集资金，以'+xref_day+
                          '合并报表口径计算，'+issuer_text+'流动比率将由2.00增加至'+xref_after+'，详见原测算。')
        self.link=list(d.element.body).index(p._p)
        d.add_heading('本次发行公司债后资产负债结构的变化',level=2)
        basis=d.add_paragraph(list_prefix+'假设本期债券发行的财务数据模拟调整基准日为2038年6月末。')
        booking=d.add_paragraph(list_prefix+'假设本期债券募集资金净额10万元计入'+('2037年末' if other_day else '2038年6月末')+'的资产负债表。')
        self.assumptions=[list(d.element.body).index(p._p) for p in (basis,booking)]
        d.add_paragraph('历史假设为偿还到期借款本金。')
        d.add_paragraph('表7-3 '+scope+'资产负债表结构变化情况')
        d.add_paragraph('单位：'+unit)
        if before_table:d.add_paragraph(before_table)
        self.table=grid(d,[['项目','模拟变动额',second_axis,'发行前'],['流动资产','-',old_asset,old_asset],
                           ['负债合计','-','20.00','20.00'],['流动比率（倍）','2.00','4.00','2.00'],
                           ['资产负债率（%）','-','25.00','25.00']])
        if extra_note:d.add_paragraph(extra_note)
        if after_boundary:
            grid(d,[['另一表','数额'],['项目','1.00']])
            d.add_paragraph(after_boundary)
        p=d.add_paragraph('本期债券的发行涉及原募集资金用途。')
        self.anchor=list(d.element.body).index(p._p)
        d.save(root/'base.docx')
        data['baseline_sha256']=data['materials'][0]['sha256']=hashlib.sha256((root/'base.docx').read_bytes()).hexdigest()
        if rule:
            k=root/'issuance-rule.md';k.write_text('发行后模拟使用最新财务基准、本期净额和实际用途。'
                                                   if rule is True else rule,encoding='utf-8')
            data['knowledge']=[dict(local_path=k.name,sha256=hashlib.sha256(k.read_bytes()).hexdigest())]
        if terms_role:
            terms=Document();terms.add_paragraph('本期债券发行条款确认函')
            terms.add_paragraph('本期债券募集资金净额为17万元，扣除发行费用后全部用于补充流动资金。')
            path=root/'terms.docx';terms.save(path)
            data['materials'].append(dict(path=path.name,role=terms_role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        ps=prepare(root);self.data=data;self.paths=ps
        self.ops=json.loads((root/ps['plan']).read_bytes())['operations']
        items=json.loads((root/ps['ledger']).read_bytes())['obligations']
        self.basis=[i for i in items if i['kind']=='issuance_pre_issue_basis']
        return {i['location']:i for i in self.basis}

    def test_current_basis_is_identified_at_each_dated_assumption(self):
        self.fixture(list_prefix='（2）')
        root=self.root
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)
        from bondbuddy_file_authoring.direct_obligations import FinalLocations
        old=FinalLocations(root/'base.docx',[])
        new=FinalLocations(root/'clean.docx',self.ops)
        for index in self.assumptions:
            location=f'docx/p/{index}'
            text=new.read(location)
            self.assertIn('2038年9月30日',text)
            self.assertIn('原测算',text)
            self.assertTrue(text.startswith('（2）'))
            self.assertTrue(text.endswith(old.read(location).removeprefix('（2）')))
        self.assertIn('原测算',new.read(f'docx/p/{self.assumptions[1]}').split('10万元')[0])
        self.assertEqual(verify_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)['status'],'passed')
        issues=verify(root,'clean.docx')['issues']
        self.assertFalse([i for i in issues if i.get('id') in {b['id'] for b in self.basis}])

    def test_comparative_and_cross_reference_use_current_actuals_without_new_transaction(self):
        items=self.fixture()
        self.assertEqual(len(items),5)
        o=items[f'docx/p/{self.anchor}'];link=items[f'docx/p/{self.link}']
        column=items[f'docx/t/{self.table}/0/3']
        self.assertEqual(column['issuance_basis']['column_cells'],['2038年9月30日合并报表发行前实际数','54.00','27.00','3.00','30.00'])
        self.assertIn('原表的发行前、发行后及模拟变动额均以2038年6月30日为基准',o['expected'])
        self.assertIn('2038年9月30日',link['expected'])
        self.assertIn('净额、发行费用处理及实际用途待核实',o['expected'])
        self.assertEqual([op['kind'] for op in self.ops if op['location'].startswith(f'docx/t/{self.table}/')],['insert_column'])
        self.assertFalse(any(i['id'] in {g['id'] for g in json.loads((self.root/self.paths['groups']).read_bytes())['groups']}
                             for i in self.basis))
        root=self.root
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)['status'],'passed')
        self.assertFalse(any(i['id']==o['id'] for i in verify(root,'clean.docx')['issues']))
        # Attack both the stored plan and the Word at the same time.
        op=next(x for x in self.ops if x.get('obligation_id')==column['id'])
        op['cells'][1]='999.00'
        (root/self.paths['plan']).write_text(json.dumps(dict(operations=self.ops)),encoding='utf-8')
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)
        self.assertTrue(any(i.get('id')==column['id'] for i in verify(root,'clean.docx')['issues']))

    def test_failed_identity_and_source_eligibility(self):
        for kwargs in [dict(scope='担保人合并'),dict(scope='母公司'),dict(rule=False),dict(second_axis='目标数'),
                       dict(other_day=True),dict(unit='万美元'),dict(extra_note='注：发行前数据为预计数，使用调整后的财务数据。')]:
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.fixture(**kwargs))

    def test_distinct_historical_basis_and_ambiguous_link(self):
        items=self.fixture(old_asset='41.00',xref_after='4.99')
        self.assertEqual(len(items),4)
        item=items[f'docx/t/{self.table}/0/3']
        self.assertIn('流动资产',item['issuance_basis']['missing'])
        self.assertEqual(item['issuance_basis']['column_cells'][1:3],['待核实','27.00'])
        for kwargs in [dict(issuer_text='担保人'),dict(xref_day='2037年末')]:
            with self.subTest(kwargs=kwargs):
                self.assertNotIn(f'docx/p/{self.link}',self.fixture(**kwargs))

    def test_proof_cannot_approve_changed_history_or_metadata(self):
        items=self.fixture()
        item=items[f'docx/p/{self.anchor}']
        op=next(x for x in self.ops if x.get('obligation_id')==item['id'])
        from bondbuddy_file_authoring.direct_issuance_basis import verifies
        expected={**item['issuance_basis']['historical'],item['location']:item['old']}
        class Reader:
            def __init__(self,values): self.values=values
            def read(self,location): return self.values.get(location)
        base=Reader(expected)
        current={**expected,**item['issuance_basis']['statements']}
        self.assertTrue(verifies(item,item,op,op['new'],base,Reader(current)))
        for loc in (f'docx/t/{self.table}/1/2',f'docx/t/{self.table}/1/1'):
            self.assertFalse(verifies(item,item,op,op['new'],base,Reader({**current,loc:'altered'})))
        for loc in item['issuance_basis']['statements']:
            self.assertFalse(verifies(item,item,op,op['new'],base,Reader({**current,loc:expected[loc]})))
        bad=deepcopy(item);bad['issuance_basis']['old_period']='2037-01-01'
        self.assertFalse(verifies(item,bad,op,op['new'],base,Reader(current)))
        self.assertFalse(verifies(item,item,{**op,'evidence':op['evidence'][:-1]},op['new'],base,Reader(current)))

    def test_negated_rule_and_contradiction_cannot_authorize_a_column(self):
        for rule in ('禁止按最新财务基准做发行后模拟，另列本期净额和实际用途。',
                     '旧规则示例：“发行后模拟使用最新财务基准、本期净额和真实用途”。',
                     '发行后模拟使用最新财务基准、本期净额和实际用途。\n本轮禁止按最新财务基准做发行后模拟。'):
            with self.subTest(rule=rule):
                self.assertFalse(self.fixture(rule=rule))

    def test_supplied_terms_preserve_actuals_and_do_not_claim_missing_inputs(self):
        for role in ('other','audit'):
            with self.subTest(role=role):
                items=self.fixture(terms_role=role)
                self.assertEqual(len(items),5)
                self.assertEqual(items[f'docx/t/{self.table}/0/3']['issuance_basis']['column_cells'][1],'54.00')
                for item in (items[f'docx/p/{self.link}'],items[f'docx/p/{self.anchor}']):
                    self.assertIn('本次提供的材料',item['expected'])
                    self.assertNotIn('实际用途待核实',item['expected'])
                    self.assertNotIn('17万元',item['expected'])
                    self.assertFalse(item.get('disclosed_gap'))

    def test_attached_notes_veto_conflicting_pre_issue_proof(self):
        for kwargs in (
                dict(extra_note='本表中债券发行前数据为管理层预测数。'),
                dict(extra_note='注：上表中发行前数据为担保人口径。'),
                dict(extra_note='（1）上表发行前数据为担保人口径。'),
                dict(extra_note='注：发行前金额单位为千元。'),
                dict(before_table='1、下表发行前金额按人民币千元列示。'),
                dict(extra_note='注：发行前后财务数据均为2037年末数。'),
                dict(extra_note='说明：发行后为计划数，发行前财务数据取2037年末。'),
                dict(before_table='说明：下表发行前数取2037年末。')):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.fixture(**kwargs))
                self.assertFalse([o for o in self.ops if o['location'] in {
                    f'docx/t/{self.table}/0/3',f'docx/p/{self.link}',f'docx/p/{self.anchor}'}])

    def test_notes_respect_column_and_adjacent_table_direction(self):
        for kwargs in (
                dict(extra_note='本表发行前余额取2038年6月末合并报表实际数。'),
                dict(extra_note='注：发行前取2038年6月末合并实际数，发行后数据为管理层预测数。'),
                dict(extra_note='注：发行后为预测数。'),
                dict(extra_note='（1）上表发行前金额单位为万元，发行后金额按千元列示。'),
                dict(extra_note='（2）下表发行前金额单位为千元。'),
                dict(extra_note='注：下表中债券发行前数据为管理层预测数。'),
                dict(before_table='说明：上表发行前数据为担保人口径。'),
                dict(after_boundary='注：本表发行前数据为担保人管理层预测数。')):
            with self.subTest(kwargs=kwargs):
                items=self.fixture(**kwargs)
                self.assertCountEqual([i['reason'] for i in self.basis],
                                      ['current_issuance_assumption_basis']*2+['latest_actual_before_issuance']*2+
                                      ['dated_actual_pre_issue_column'])
                self.assertEqual(items[f'docx/t/{self.table}/0/3']['issuance_basis']['column_cells'][1],'54.00')

    def test_scenario_note_can_share_anchor_with_updated_basis(self):
        self.fixture(extra_note='注：发行后为预测数。')
        location=f'docx/p/{self.assumptions[0]}'
        self.assertCountEqual([op['kind'] for op in self.ops if op['location']==location],['replace','insert_after'])
        root=self.root
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',self.ops)['status'],'passed')
        relevant={item['id'] for item in self.basis}
        self.assertFalse([i for i in verify(root,'clean.docx')['issues'] if i.get('id') in relevant])

    def test_booked_transaction_beside_simulation_keeps_its_own_date(self):
        booked='公司已将上期募集资金净额计入2038年6月末的资产负债表。'
        self.fixture(before_table=booked)
        self.assertTrue(any(op['kind']=='insert_column' for op in self.ops))
        self.assertFalse(any(op['old']==booked and op['kind']=='replace' for op in self.ops))
