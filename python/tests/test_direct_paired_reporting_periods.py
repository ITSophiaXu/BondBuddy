import hashlib
import json
import unittest
from copy import deepcopy

from docx import Document

from bondbuddy_file_authoring.direct_financial_ratio_schedules import paired_period_header
from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, bind_protected_edits, verify_protected_edits
from test_direct_component_share import grid
import test_direct_financial_ratio_schedules as fixtures


class PairedReportingPeriods(unittest.TestCase):
    def test_numeric_fields_roll_together_and_keep_the_original_typography(self):
        examples = [
            ('2038年1-6月/6月末（合并）', '2038年1-10月/10月末（合并）'),
            ('2038年1-6月及6月末', '2038年1-10月及10月末'),
            ('2038年1-6月/6月30日', '2038年1-10月/10月31日'),
            ('2038年１－０６月／０６月末（合并口径，单位：万元）', '2038年１－１０月／１０月末（合并口径，单位：万元）'),
            (' 2038年1 至 6月 ／ 6月30日 （单位：人民币万元） ', ' 2038年1 至 10月 ／ 10月31日 （单位：人民币万元） '),
        ]
        for header, expected in examples:
            with self.subTest(header=header):
                self.assertEqual(paired_period_header(header, '2038-06-30', '2038-10-31',
                                 scope='consolidated', unit='万元'), expected)
        header = '2038年1-6月/6月末（母公司）'
        self.assertEqual(paired_period_header(header, '2038-06-30', '2039-03-31', scope='parent'),
                         '2039年1-3月/3月末（母公司）')

    def test_preserves_every_date_when_a_component_or_an_annotation_is_unproved(self):
        for header in ['2038年1-6月/5月末', '2038年1-6月/6月29日', '2038年1-6月/6月末/7月末',
                       '2038年1-6月及上期末', '2038年1-6月对照7月', '2038年1-6月（另列2037年度）',
                       '2038年1-6月或6月末', '2038年1-6月/6月末（未经审计）', '2038年1-6月/6月末（已审计）',
                       '2038年1-6月/6月末（来源：管理层估算）', '2038年1-6月/6月末（单位：亿元）',
                       '2038年1-6月/6月末（母公司）', '2038年1-6月/6月末（合并）（按条件调整）',
                       '2038年6月末及1-6月', '2038年1-6月／6.30', '2038年1-6月及本期',
                       '2038年1-6月（另计30日）']:
            with self.subTest(header=header):
                self.assertEqual(paired_period_header(header, '2038-06-30', '2038-09-30',
                                 scope='consolidated', unit='万元'), header)
        for header in ['2038年1-6月', '2038年6月末', '2038年6月30日', '2038年度', '2038年1-6月（合并）']:
            with self.subTest(single_period=header):
                self.assertIsNone(paired_period_header(header, '2038-06-30', '2038-09-30'))

    def test_verified_word_rolls_the_entire_column_or_retains_it(self):
        fixture = fixtures.RollingRatioSchedules()
        self.addCleanup(fixture.doCleanups)
        fixture.job()
        root = fixture.root
        base = root/'base.docx'
        document = Document(base)
        expected = {}
        for header, new_header in [
                ('2038年1-6月/6月末（合并）', '2038年1-9月/9月末（合并）'),
                ('2038年1-6月及6月末', '2038年1-9月及9月末'),
                ('2038年1-6月/6月30日', '2038年1-9月/9月30日'),
                ('2038年1-6月/6月末（单位：万元）', '2038年1-9月/9月末（单位：万元）'),
                ('2038年1-6月/6月末（未经审计）', None),
                ('2038年1-6月/6月29日', None),
                ('2038年1-6月及5月末', None),
                ('2038年1-6月/6月末/7月末', None),
                ('2038年1-6月/6月末（来源：管理层估算）', None)]:
            document.add_paragraph('表8-1 发行人主要盈利能力指标')
            document.add_paragraph('单位：万元')
            index = grid(document, [['项目', header, '2037年度/末'], ['营业收入', '10', '12'],
                                    ['营业成本', '8', '9'], ['营业毛利率（%）', '20.00', '25.00']])
            document.add_paragraph('1.营业毛利率=（营业收入-营业成本）/营业收入')
            expected[index] = (len(document.tables)-1, header, new_header)
        document.save(base)
        manifest = json.loads((root/'input.json').read_bytes())
        manifest['baseline_sha256'] = manifest['materials'][0]['sha256'] = hashlib.sha256(base.read_bytes()).hexdigest()
        (root/'input.json').write_text(json.dumps(manifest), encoding='utf-8')
        paths = prepare(root)
        plan = json.loads((root/paths['plan']).read_bytes())['operations']
        by_location = {op['location']: op for op in plan}
        clean, tracked = root/'paired-clean.docx', root/'paired-tracked.docx'
        apply_protected_edits(base, tracked, clean, 'QA', plan)
        self.assertEqual(verify_protected_edits(base, tracked, clean, 'QA', plan)['status'], 'passed')
        self.assertTrue(verify(root, clean)['ok'])
        result = Document(clean)
        for index, (ordinal, header, new_header) in expected.items():
            with self.subTest(header=header):
                values = [row.cells[1].text for row in result.tables[ordinal].rows]
                locations = [f'docx/t/{index}/{row}/1' for row in range(4)]
                if new_header is None:
                    self.assertEqual(values, [header, '10', '8', '20.00'])
                    self.assertTrue(all(loc not in by_location for loc in locations))
                    continue
                self.assertEqual(values, [new_header, '24', '24', '0.00'])
                header_op = by_location[locations[0]]
                self.assertEqual(header_op['field_binding']['kind'], 'paired_reporting_period')
                forged = deepcopy(header_op)
                forged['field_binding']['new'] = forged['new'] = new_header.replace('9月末', '8月末').replace('9月30日', '8月30日')
                self.assertEqual(bind_protected_edits(base, 'QA', [forged])['status'], 'failed')
