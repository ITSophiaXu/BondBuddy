"""Synthetic checks for deterministic financial-table proposals and batched inspect."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring import financial_map as fm
from bondbuddy_file_authoring.fixed_edit import load_editor
from bondbuddy_file_authoring.template_manifest import node_text, sha

PYTHON_ROOT = Path(__file__).resolve().parents[1]

ROWS = [  # label, 2025-06 (wan), 2024 (wan), 2023 (wan)
    ('货币资金', '1,000.00', '900.00', '800.00'),
    ('应收账款', '500.00', '400.00', '300.00'),
    ('资产总计', '10,000.00', '9,000.00', '8,000.00'),
    ('负债合计', '6,000.00', '5,500.00', '5,000.00'),
    ('所有者权益合计', '4,000.00', '3,500.00', '3,000.00'),
]


def baseline(path: Path, extra_note_row=False):
    doc = Document()
    doc.add_heading('第五章 财务会计信息', level=1)
    doc.add_paragraph('截至2025年6月末，发行人资产总计为10,000.00万元。')
    doc.add_paragraph('表5-1 发行人最近两年及一期末合并资产负债表')
    doc.add_paragraph('单位：万元')
    rows = ROWS + ([('银行存款', '700.00', '600.00', '500.00')] if extra_note_row else [])
    table = doc.add_table(rows=len(rows) + 1, cols=4)
    for c, text in enumerate(['项目', '2025年6月末', '2024年末', '2023年末']):
        table.cell(0, c).text = text
    for r, row in enumerate(rows, 1):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    doc.add_paragraph('其他说明。')
    doc.save(path)


def workbook(path: Path, opening_cash=9_000_000.0, duplicate=False):
    wb = Workbook()
    ws = wb.active
    ws.title = '01合并资产负债表'
    ws.append(['合并资产负债表'])
    ws.append(['编制单位：测试发行人有限公司', '2025年9月30日', '金额单位：人民币元'])
    ws.append(['项目', '行次', '期末余额', '年初余额'])
    ws.append(['货币资金', 1, 12_345_678.0, opening_cash])
    ws.append(['应收账款', 2, 4_560_000.0, 4_000_000.0])
    if duplicate:
        ws.append(['应收账款', 3, 1.0, 2.0])
    ws.append(['资产总计', 3, 105_000_000.0, 90_000_000.0])
    ws.append(['负债合计', 4, 60_000_000.0, 55_000_000.0])
    # A broken total formula in the source workbook is derived by identity.
    ws.append(['所有者权益合计', 5, '#REF!', 35_000_000.0])
    wb.save(path)


def notes(path: Path):
    doc = Document()
    doc.add_paragraph('2025年9月30日财务报表附注')
    doc.add_paragraph('1、货币资金')
    doc.add_paragraph('单位：元')
    table = doc.add_table(rows=3, cols=3)
    for r, row in enumerate([('项目', '期末余额', '期初余额'), ('银行存款', '8,000,000.00', '6,000,000.00'),
                             ('库存现金', '10.00', '20.00')]):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    doc.save(path)


class FinancialMapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for name in ('materials', 'scratch', 'output'):
            (self.root / name).mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def workspace(self, **options):
        base = self.root / 'materials' / 'm0.docx'
        baseline(base, options.get('extra_note_row', False))
        workbook(self.root / 'materials' / 'm1.xlsx', options.get('opening_cash', 9_000_000.0), options.get('duplicate', False))
        materials = [{'path': 'materials/m0.docx', 'filename': '原稿.docx', 'editing_baseline': True,
                      'source_information': {'relation': 'same_issuer'}},
                     {'path': 'materials/m1.xlsx', 'filename': '报表.xlsx', 'editing_baseline': False,
                      'source_information': None}]
        if options.get('notes'):
            notes(self.root / 'materials' / 'm2.docx')
            materials.append({'path': 'materials/m2.docx', 'filename': '附注.docx', 'editing_baseline': False,
                              'source_information': None})
        data = {'version': 'codex-file-input-v1', 'input_hash': 'a' * 64, 'baseline_path': 'materials/m0.docx',
                'baseline_sha256': sha(base.read_bytes()), 'revision_author': 'BondBuddy-test',
                'revision_date': '2026-12-01T00:00:00Z', 'materials': materials}
        if options.get('target'):
            data['target'] = {'details': {'target_reporting_periods': options['target']}}
        (self.root / 'input.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def run_tool(self, *args, module='financial_map'):
        env = dict(os.environ, PYTHONPATH=str(PYTHON_ROOT))
        return subprocess.run([sys.executable, '-B', '-m', f'bondbuddy_file_authoring.{module}', *args],
                              cwd=self.root, env=env, capture_output=True, text=True, timeout=120)

    def test_periods_and_labels(self):
        self.assertEqual(fm.parse_period('2025年1-9月'), fm.Period(date(2025, 9, 30), 'flow'))
        self.assertEqual(fm.parse_period('2024年末'), fm.Period(date(2024, 12, 31), 'point'))
        self.assertIsNone(fm.parse_period('2025年6月15日'))
        plan = fm.plan_periods([date(2025, 6, 30), date(2024, 12, 31), date(2023, 12, 31)],
                               [date(2025, 9, 30), date(2024, 12, 31), date(2023, 12, 31)])
        self.assertEqual(plan.mode, 'replace_latest')
        self.assertEqual(fm.replace_periods('2025年1-6月/6月末', plan), '2025年1-9月/9月末')
        self.assertEqual(fm.replace_periods('2024年末', plan), '2024年末')
        roll = fm.plan_periods([date(2024, 12, 31), date(2023, 12, 31), date(2022, 12, 31)],
                               [date(2025, 12, 31), date(2024, 12, 31), date(2023, 12, 31)])
        self.assertEqual(roll.mode, 'roll')
        self.assertEqual(fm.normalize('  四、利润总额（亏损总额以“－”号填列）'), '利润总额')
        self.assertEqual(fm.normalize('其中：应收账款'), '应收账款')
        self.assertEqual(fm.fmt_like(103030.2645, '90,817.93'), '103,030.26')
        self.assertEqual(fm.fmt_like(-3406.5555, '3,091.63'), '-3,406.56')

    def test_confirmed_table_proposes_controlled_operations_that_apply(self):
        self.workspace()
        result = self.run_tool('--input', 'input.json', '--operations', 'output/operations.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary['status'], 'proposed')
        self.assertEqual(summary['period_plan']['mode'], 'replace_latest')
        ops = json.loads((self.root / 'scratch' / 'financial-ops.json').read_text(encoding='utf-8'))
        after = {op['before']: op['after'] for op in ops}
        self.assertEqual(after['2025年6月末'], '2025年9月末')
        self.assertEqual(after['1,000.00'], '1,234.57')
        self.assertEqual(after['10,000.00'], '10,500.00')
        # #REF! total is derived from assets - liabilities, then confirmed by history.
        self.assertEqual(after['4,000.00'], '4,500.00')
        self.assertNotIn('900.00', after)  # unchanged historical column is never rewritten
        self.assertTrue(all(op['kind'] == 'replace_cell_text' and op['reason'] for op in ops))
        applied = self.run_tool('apply', '--input', 'input.json', '--operations', 'output/operations.json',
                                '--operation-file', 'scratch/financial-ops.json', module='fixed_edit')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        _data, _source, _raw, _log, editor = load_editor(self.root / 'input.json', self.root / 'output' / 'operations.json')
        texts = [node_text(node) for key, (_part, node) in editor.nodes.items() if '#table:' in key]
        self.assertIn('2025年9月末', texts[0])
        self.assertIn('1,234.57', texts[0])
        report = json.loads((self.root / 'scratch' / 'financial-map.json').read_text(encoding='utf-8'))
        self.assertEqual(report['content_review'], 'not_performed')
        self.assertTrue(any(f['kind'] == 'derived' for f in report['sources']['reconciliation']))

    def test_historical_mismatch_blocks_table(self):
        self.workspace(opening_cash=1.0)  # 2024 cash disagrees with the prospectus
        from openpyxl import load_workbook
        wb_path = self.root / 'materials' / 'm1.xlsx'
        wb = load_workbook(wb_path)
        wb.active['D5'] = 1.0  # receivables opening disagrees too: the row mapping is not trusted
        wb.save(wb_path)
        result = self.run_tool('--input', 'input.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['operation_count'], 0)
        report = json.loads((self.root / 'scratch' / 'financial-map.json').read_text(encoding='utf-8'))
        self.assertEqual(report['tables'][0]['status'], 'verify_failed')
        self.assertTrue(report['tables'][0]['check_failed'])
        self.assertFalse((self.root / 'scratch' / 'financial-ops.json').exists())

    def test_duplicate_source_labels_are_not_guessed(self):
        self.workspace(duplicate=True)
        result = self.run_tool('--input', 'input.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        ops = json.loads((self.root / 'scratch' / 'financial-ops.json').read_text(encoding='utf-8'))
        self.assertNotIn('500.00', {op['before'] for op in ops})
        report = json.loads((self.root / 'scratch' / 'financial-map.json').read_text(encoding='utf-8'))
        self.assertTrue(any('应收账款' in p for p in report['tables'][0]['pending']))

    def test_note_rows_need_their_own_confirmation(self):
        self.workspace(extra_note_row=True, notes=True)
        result = self.run_tool('--input', 'input.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        ops = json.loads((self.root / 'scratch' / 'financial-ops.json').read_text(encoding='utf-8'))
        befores = {op['before'] for op in ops}
        # Bank deposits come only from notes and the note opening (600.00) confirms the row.
        self.assertIn('700.00', befores)
        self.assertEqual(next(op['after'] for op in ops if op['before'] == '700.00'), '800.00')

    def test_explicit_target_periods_and_direct_format(self):
        target = [{'scope': 'consolidated', 'start': s, 'end': e, 'period_kind': k, 'status': 'user_asserted'}
                  for s, e, k in [('2025-01-01', '2025-09-30', 'interim'), ('2024-01-01', '2024-12-31', 'annual'),
                                  ('2023-01-01', '2023-12-31', 'annual')]]
        self.workspace(target=target)
        result = self.run_tool('--input', 'input.json', '--format', 'direct')
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads((self.root / 'scratch' / 'financial-plan.json').read_text(encoding='utf-8'))
        self.assertEqual(plan['version'], 'direct-batch-v1')
        self.assertTrue(all(set(op) == {'location', 'old', 'new'} for op in plan['operations']))
        applied = self.run_tool('apply', '--plan', 'scratch/financial-plan.json', module='direct_batch')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue((self.root / 'output' / 'tracked.docx').is_file())

    def test_small_batch_policy_splits_files(self):
        self.workspace()
        (self.root / 'authoring-batch-policy.json').write_bytes(b'{"version":"authoring-output-limit-retry-v1"}\n')
        result = self.run_tool('--input', 'input.json')
        summary = json.loads(result.stdout)
        self.assertTrue(summary['operation_files'])
        for name in summary['operation_files']:
            self.assertLessEqual(len(json.loads((self.root / name).read_text(encoding='utf-8'))), fm.CONTROLLED_BATCH)

    def test_statement_rows_without_history_are_kept_apart(self):
        self.workspace()
        base = self.root / 'materials' / 'm0.docx'
        doc = Document(base)
        doc.add_paragraph('表5-2 发行人最近两年及一期合并利润表')
        doc.add_paragraph('单位：万元')
        table = doc.add_table(rows=3, cols=4)
        for r, row in enumerate([('项目', '2025年1-6月', '2024年度', '2023年度'), ('营业收入', '300.00', '700.00', '600.00'),
                                 ('净利润', '30.00', '70.00', '60.00')]):
            for c, text in enumerate(row):
                table.cell(r, c).text = text
        doc.save(base)
        wb_path = self.root / 'materials' / 'm1.xlsx'
        from openpyxl import load_workbook
        wb = load_workbook(wb_path)
        ws = wb.create_sheet('02合并利润表')
        for row in (['合并利润表'], ['编制单位：测试发行人有限公司', '2025年1-9月', '金额单位：人民币元'],
                    ['项目', '行次', '本期金额', '上期金额'], ['营业收入', 1, 5_000_000.0, 4_000_000.0],
                    ['净利润', 2, 500_000.0, 400_000.0]):
            ws.append(row)
        wb.save(wb_path)
        data = json.loads((self.root / 'input.json').read_text(encoding='utf-8'))
        data['baseline_sha256'] = sha(base.read_bytes())
        (self.root / 'input.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        result = self.run_tool('--input', 'input.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary['unconfirmed_operation_files'], ['scratch/financial-ops-unconfirmed.json'])
        unconfirmed = json.loads((self.root / 'scratch' / 'financial-ops-unconfirmed.json').read_text(encoding='utf-8'))
        self.assertEqual({op['before']: op['after'] for op in unconfirmed}['300.00'], '500.00')
        confirmed = json.loads((self.root / 'scratch' / 'financial-ops.json').read_text(encoding='utf-8'))
        self.assertNotIn('300.00', {op['before'] for op in confirmed})
        self.assertTrue(all(op['id'].startswith('fu_') for op in unconfirmed))

    def test_text_layer_statement_columns_follow_positions(self):
        def word(text, x0, top):
            return {'text': text, 'x0': x0, 'x1': x0 + 6 * len(text), 'top': top}
        words = [word('期末余额', 260, 40), word('期初余额', 420, 40), word('项目', 20, 52),
                 word('合并', 220, 52), word('公司', 300, 52), word('合并', 380, 52), word('公司', 460, 52),
                 # 货币资金: all four columns; 预付款项: company opening is blank.
                 word('货币资金', 20, 70), word('100.00', 224, 70), word('80.00', 310, 70), word('90.00', 384, 70), word('70.00', 470, 70),
                 word('预付款项', 20, 84), word('八、3', 120, 84), word('5.00', 230, 84), word('4.00', 316, 84), word('3.00', 390, 84)]
        ds = fm.Dataset()
        head = '合并及公司资产负债表 2026年6月30日 金额单位：元'
        self.assertTrue(fm.statement_page_records(ds, words, head, 'p1', 'balance'))
        ds.build()
        get = lambda scope, key, end: ds.get(scope, key, end).value
        self.assertEqual(get('consolidated', '预付款项', date(2026, 6, 30)), 5.0)
        self.assertEqual(get('parent', '预付款项', date(2026, 6, 30)), 4.0)
        self.assertEqual(get('consolidated', '预付款项', date(2025, 12, 31)), 3.0)
        self.assertIsNone(ds.get('parent', '预付款项', date(2025, 12, 31)))
        self.assertEqual(get('parent', '货币资金', date(2025, 12, 31)), 70.0)

    def test_output_must_stay_in_scratch(self):
        self.workspace()
        result = self.run_tool('--input', 'input.json', '--out-dir', 'output')
        self.assertEqual(result.returncode, 1)
        self.assertIn('FINANCIAL_MAP_OUTPUT_UNSAFE', result.stderr)

    def test_empty_structural_table_row_does_not_crash(self):
        self.workspace()
        base = self.root / 'materials' / 'm0.docx'
        doc = Document(base)
        row = doc.tables[0].add_row()._tr
        for cell in list(row.tc_lst):
            row.remove(cell)
        doc.save(base)
        data = json.loads((self.root / 'input.json').read_text(encoding='utf-8'))
        data['baseline_sha256'] = sha(base.read_bytes())
        (self.root / 'input.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        result = self.run_tool('--input', 'input.json')
        self.assertEqual(result.returncode, 0, result.stderr)


class BatchedInspectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        base = self.root / 'm0.docx'
        baseline(base)
        (self.root / 'input.json').write_text(json.dumps({
            'input_hash': 'b' * 64, 'baseline_path': 'm0.docx', 'baseline_sha256': sha(base.read_bytes()),
            'revision_author': 'BondBuddy-test'}), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def inspect(self, *args):
        env = dict(os.environ, PYTHONPATH=str(PYTHON_ROOT))
        result = subprocess.run([sys.executable, '-B', '-m', 'bondbuddy_file_authoring.fixed_edit', 'inspect',
                                 '--input', 'input.json', *args], cwd=self.root, env=env, capture_output=True,
                                text=True, timeout=120)
        return result

    def test_grid_nodes_and_find(self):
        _data, _source, _raw, _log, editor = load_editor(self.root / 'input.json')
        table_id = next(key for key in editor.nodes if '#table:' in key)
        grid = json.loads(self.inspect('--grid', table_id).stdout)
        self.assertEqual(grid['version'], 'word-edit-grid-v1')
        self.assertEqual([c['text'] for c in grid['rows'][0]['cells']], ['项目', '2025年6月末', '2024年末', '2023年末'])
        cell_ids = [c['node_id'] for c in grid['rows'][1]['cells']]
        nodes = json.loads(self.inspect('--nodes', json.dumps(cell_ids)).stdout)
        self.assertEqual([n['node_id'] for n in nodes['nodes']], cell_ids)
        found = json.loads(self.inspect('--find', json.dumps(['2025年6月末', '不存在的词']), '--limit', '5').stdout)
        kinds = {hit['kind'] for hit in found['results']['2025年6月末']}
        self.assertEqual(kinds, {'paragraph', 'cell'})
        self.assertEqual(found['results']['不存在的词'], [])
        conflict = self.inspect('--grid', table_id, '--find', '["x"]')
        self.assertEqual(conflict.returncode, 1)
        self.assertIn('WORD_EDIT_ARGUMENT_CONFLICT', conflict.stderr)
        bad = self.inspect('--nodes', json.dumps(['missing']))
        self.assertIn('WORD_EDIT_NODE_NOT_FOUND', bad.stderr)

    def test_key_lookup_follows_inserted_nodes(self):
        _data, _source, _raw, _log, editor = load_editor(self.root / 'input.json')
        row_id = next(key for key in editor.nodes if '#row:' in key)
        editor.apply({'id': 'new_row', 'kind': 'insert_row', 'node_id': row_id, 'before': node_text(editor.nodes[row_id][1]),
                      'values': ['新增', '1', '2', '3']})
        cell = editor.nodes['op:new_row:cell:0'][1]
        self.assertEqual(editor.key_of(cell), 'op:new_row:cell:0')
        editor.apply({'id': 'edit_new', 'kind': 'replace_cell_text', 'node_id': 'op:new_row:cell:1', 'before': '1', 'after': '9'})
        self.assertEqual(node_text(editor.nodes['op:new_row:cell:1'][1]), '9')


if __name__ == '__main__':
    unittest.main()
