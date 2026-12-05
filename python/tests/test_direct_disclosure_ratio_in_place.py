from copy import deepcopy
import unittest

import test_direct_financial_ratio_schedules as fixtures
from bondbuddy_file_authoring.direct_obligations import FinalLocations, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


class RollingRatioProse(unittest.TestCase):
    job=fixtures.RollingRatioSchedules.job

    def run_prose(self,text):
        self.job(paragraph=text)
        document=self.root/'accepted.docx'
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',document,'Synthetic QA',self.ops)
        self.assertTrue(verify(self.root,document)['ok'])
        return FinalLocations(document,self.ops).read(f'docx/p/{self.p}')

    def test_connector_without_a_metric_is_ordinary_prose(self):
        prose='最近一年及一期，发行人分别为两个项目提供管理服务。'
        self.assertEqual(self.run_prose(prose),prose)

    def test_retrospective_qualifiers_apply_to_both_word_paths(self):
        lead='2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00'
        for suffix in ['，以上指标均按母公司口径计算。','。上述指标按母公司口径计算。',
                       '，以上指标为管理层预测结果。','。上述指标取自海盛有限公司报表。',
                       '。以上数据并非发行人合并报表实际数。','。上述数字为集团母公司口径。',
                       '；上述数值为管理层预测值。','、上述数值根据行业均值估算。',
                       '，上述数值来自行业估算。']:
            with self.subTest(suffix=suffix):
                self.assertEqual(self.run_prose(lead+suffix),lead+suffix)
                self.assertFalse(any(o['location']==f'docx/p/{self.p}' and '应收账款周转率为2.00' in o['new'] for o in self.ops))
        prose=lead+'。上述指标按发行人合并报表口径计算。'
        self.assertEqual(self.run_prose(prose),prose.replace('1-6月','1-9月').replace('和1.00','和2.00'))

    def test_mixed_ratio_and_amount_only_replays_proved_spans(self):
        source=('2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00。'
                '报告期内，发行人营业收入分别为12.00万元和10.00万元。'
                '此前项目预算金额为300万元，预计于2038年12月末完成。')
        expected=source.replace('1-6月','1-9月').replace('和1.00','和2.00').replace('和10.00','和24.00')
        self.assertEqual(self.run_prose(source),expected)
        loc=f'docx/p/{self.p}'
        for a,b in [('300万元','999万元'),('2038年12月末','2039年12月末')]:
            with self.subTest(tampering=a):
                plan=deepcopy(self.ops)
                op=next(o for o in plan if o['kind']=='replace' and o['location']==loc)
                op['new']=op['field_binding']['new']=op['new'].replace(a,b)
                with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
                    apply_protected_edits(self.root/'base.docx',self.root/'bad.docx',self.root/'bad-clean.docx','Synthetic QA',plan)
                start=source.index(a)
                field={'start':start,'end':start+len(a),'value':b}
                op['field_binding']['other_spans'].append(field)
                with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
                    apply_protected_edits(self.root/'base.docx',self.root/'bad.docx',self.root/'bad-clean.docx','Synthetic QA',plan)

    def test_named_forecast_or_estimate_qualifies_its_own_metric(self):
        receivables='2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00。'
        inventory='2037年、2038年1-6月，发行人存货周转率分别为0.78及0.40。'
        for prefix,tail in [('', '上述存货周转率为管理层预测值。'),
                            ('', '上述存货周转率取自行业估算。'),
                            (receivables, '以上存货指标为管理层预测值。')]:
            with self.subTest(prefix=prefix,tail=tail):
                original=prefix+inventory+tail
                expected=prefix.replace('1-6月','1-9月').replace('和1.00','和2.00')+inventory+tail
                self.assertEqual(self.run_prose(original),expected)
                self.assertFalse(any(o['location']==f'docx/p/{self.p}' and '存货周转率为0.80' in o['new'] for o in self.ops))

    def test_next_paragraph_can_limit_the_scope_of_the_preceding_series(self):
        import hashlib
        import json
        from docx import Document
        from bondbuddy_file_authoring.direct_obligations import prepare
        source='2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00。'
        self.job(paragraph=source)
        path=self.root/'base.docx'
        doc=Document(path)
        anchor=next(p for p in doc.paragraphs if p.text==source)
        other=doc.add_paragraph('注：上述数字为集团母公司口径。')
        anchor._p.addnext(other._p)
        doc.save(path)
        config=json.loads((self.root/'input.json').read_bytes())
        config['baseline_sha256']=config['materials'][0]['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        (self.root/'input.json').write_text(json.dumps(config),encoding='utf-8')
        info=prepare(self.root)
        plan=json.loads((self.root/info['plan']).read_bytes())['operations']
        final=self.root/'accepted.docx'
        apply_protected_edits(path,self.root/'tracked.docx',final,'Synthetic QA',plan)
        self.assertTrue(verify(self.root,final)['ok'])
        self.assertEqual(FinalLocations(final,plan).read(f'docx/p/{self.p}'),source)
        self.assertFalse(any(o['location']==f'docx/p/{self.p}' and '应收账款周转率为2.00' in o['new'] for o in plan))

    def test_existing_turnover_series_changes_at_the_bound_date_and_amount(self):
        text='2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00。其他文字照录。'
        self.assertEqual(self.run_prose(text),text.replace('1-6月','1-9月').replace('和1.00','和2.00'))

    def test_relative_window_requires_history_and_exact_statement_scope(self):
        positive='最近一年及一期，发行人存货周转率分别为0.78及0.40。'
        self.assertEqual(self.run_prose(positive),positive.replace('及0.40','及0.80'))
        for text in [positive.replace('0.78','0.77'),positive.replace('发行人','担保人'),
                     positive.replace('分别为','预算分别为'),positive.replace('0.40。','0.40万元。'),
                     '2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00，另项收益为789万元。']:
            with self.subTest(text=text):
                self.assertEqual(self.run_prose(text),text)

    def test_named_numerator_and_denominator_require_matching_historical_shares(self):
        text='最近一年及一期末，发行人流动资产占总资产比重分别为30.00%和50.00%。'
        self.assertEqual(self.run_prose(text),text.replace('和50.00%','和60.00%'))
        bad=text.replace('30.00%','11.00%')
        self.assertEqual(self.run_prose(bad),bad)

    def test_guard_rejects_a_forged_ratio_unrelated_word_change_or_absent_table_witness(self):
        source='最近一年及一期，发行人应收账款周转率分别为1.30和1.00。保留说明。'
        self.assertIn('和2.00',self.run_prose(source))
        paragraph=f'docx/p/{self.p}'
        for variant in ('wrong_ratio','prose','unbound_cell','law'):
            with self.subTest(variant=variant):
                plan=deepcopy(self.ops)
                op=next(o for o in plan if o['kind']=='replace' and o['location']==paragraph)
                binding=op['field_binding']
                field,=binding['ratio_cells']
                if variant=='wrong_ratio':
                    op['new']=op['new'].replace('和2.00','和8.00')
                    field['value']='8.00'
                elif variant=='prose':
                    op['new']=op['new'].replace('保留说明','改写说明')
                elif variant=='law':
                    op['new']=op['new'].replace('保留说明','应当还款')
                else:
                    plan[:]=[o for o in plan if o['location']!=field['cell']]
                binding['new']=op['new']
                with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
                    apply_protected_edits(self.root/'base.docx',self.root/'bad.docx',self.root/'bad-clean.docx','Synthetic QA',plan)
