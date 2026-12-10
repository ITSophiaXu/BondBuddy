"""Deterministic synthetic documents. The oracle never imports product code.

Every oracle answer comes from the generator's Decimal parameters. Private
samples must never be copied here. Attributes are test-only stable locations.
"""
from dataclasses import dataclass
from decimal import Decimal
import calendar
import random
from pathlib import Path
from docx import Document
from openpyxl import Workbook

TAG = '{urn:bondbuddy:synthetic-oracle}id'
SCALES = {'元': Decimal(1), '万元': Decimal(10)**4, '亿元': Decimal(10)**8}
TRANSFORMS = ('identity', 'rename', 'members', 'scale', 'perturb', 'annual',
              'quarter', 'half', 'unit', 'precision', 'rows', 'columns',
              'tables', 'sections', 'continued', 'omitted_header', 'alias', 'width', 'ordinal')


@dataclass
class Fixture:
    original: object
    source: object
    workbook: object
    answers: dict
    data: dict
    root_cause: str

    def save(self, folder):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.original.save(folder / 'original.docx')
        self.source.save(folder / 'notes.docx')
        self.workbook.save(folder / 'statements.xlsx')


def generate(seed=7103, transform='identity', case='update', stable=0):
    rng = random.Random(seed)
    issuer = '虚构' + ''.join(rng.choice('岚澄枫禾辰汐珀岳') for _ in range(8)) + '有限公司'
    if transform == 'rename':
        issuer = '虚构' + ''.join(rng.choice('棠柏檀枢榕棣杉榆') for _ in range(8)) + '股份有限公司'
    year = rng.randrange(2032, 2085)
    month = {'quarter': 3, 'half': 6, 'annual': 12}.get(transform, 9)
    end = f'{year}-{month:02d}-{calendar.monthrange(year, month)[1]}'
    period = f'{year}年{month}月末'
    measure = '亿元' if transform == 'unit' else '万元'
    precision = 4 if transform == 'precision' else 2
    factor = Decimal(17) if transform == 'scale' else Decimal(1)
    amount = Decimal(rng.randrange(20000, 80000)) * 10000 * factor
    if transform == 'perturb':
        amount += Decimal(rng.randrange(100, 800)) * 10000
    liabilities = (amount * Decimal('0.4')).quantize(Decimal(1))
    rows = [('资产总计', amount), ('负债合计', liabilities), ('所有者权益合计', amount-liabilities),
            ('货币资金', amount * Decimal('0.1'))]
    if transform == 'rows':
        rng.shuffle(rows)
    if transform == 'alias':
        rows = [('总资产' if a == '资产总计' else a, v) for a, v in rows]
    original = Document(); source = Document(); answers = {}
    for doc in (original, source):
        doc.add_paragraph(issuer)
        doc.add_paragraph('第五节 财务信息', 'Heading 1')
        doc.add_paragraph(f'发行人合并资产负债表 单位：{measure}')
    wb = Workbook(); ws = wb.active; ws.title = '合并资产负债表'
    ws.append([issuer]); ws.append(['单位：' + measure]); ws.append(['项目', '行次', period])
    def literal(v):
        return f'{v / SCALES[measure]:.{precision}f}'
    def add_table(doc, values, start=0, no_header=False):
        table = doc.add_table(rows=0, cols=2)
        if not no_header:
            cells = table.add_row().cells
            cells[0].text = '项目'; cells[1].text = period
        for i, (name, value) in enumerate(values, start):
            cells = table.add_row().cells
            cells[0].text = name
            cells[1].text = literal(value)
            cells[1].paragraphs[0]._p.set(TAG, f'cell-{i}')
        return table
    observed = [(a, v if case in ('correct', 'missing', 'ambiguous') or i else v / 2)
                for i, (a, v) in enumerate(rows)]
    add_table(original, observed)
    if case != 'missing':
        if transform in ('continued', 'omitted_header'):
            add_table(source, rows[:2])
            source.add_paragraph('合并资产负债表（续）')
            add_table(source, rows[2:], 2, transform == 'omitted_header')
        else:
            add_table(source, rows)
        if case == 'ambiguous':
            source.add_paragraph(f'发行人合并资产负债表 单位：{measure}')
            add_table(source, [(a, v * 2) for a, v in rows])
    for i, ((_, v), (_, old)) in enumerate(zip(rows, observed)):
        answers[f'cell-{i}'] = {'expected': literal(v if case != 'missing' else old),
                                'root': 'R2' if case == 'ambiguous' else 'R10'}
        ws.append([rows[i][0], i+1, float(v / SCALES[measure])])
    # A stable cohort at independent physical positions (the 353-class guard).
    for i in range(stable):
        p = original.add_paragraph(f'截至{period}，发行人资产总计为{literal(amount)}{measure}。')
        p._p.set(TAG, f'stable-{i}')
        answers[f'stable-{i}'] = {'expected': p.text, 'root': 'R3'}
    # Rich structures are generated even when the baseline cannot resolve them.
    captions = ['发行人其他应收款按性质构成', '发行人租赁负债按主体明细', '发行人存货明细',
                '发行人合并利润表', '发行人合并现金流量表', '发行人母公司资产负债表',
                '发行人长期应付款含专项明细', '发行人长期应付款不含专项明细',
                '发行人有息长期借款明细', '发行人一年内到期的长期借款明细']
    if transform in ('tables', 'sections'): captions.reverse()
    for caption in captions:
        source.add_paragraph(caption + ' 单位：' + measure)
        labels = (['项目', period, period, period], ['项目', '账面余额', '坏账准备', '账面价值'])
        table = source.add_table(rows=0, cols=4)
        for vs in labels:
            for c, v in zip(table.add_row().cells, vs): c.text = v
        members = ['性质甲', '其中：性质乙', '小计', '合计']
        if transform == 'members': members.insert(1, issuer + '虚构子公司')
        for name in members:
            for c, v in zip(table.add_row().cells, [name, literal(amount), '—', '']): c.text = v
    # Flow statements carry their own standard labels and start dates rather
    # than borrowing balance-sheet periods or generic note members.
    for caption, entries in [('合并利润表', [('营业收入', amount), ('净利润', amount/10)]),
                             ('合并现金流量表', [('经营活动产生的现金流量净额', amount/5)])]:
        source.add_paragraph('发行人' + caption + ' 单位：' + measure)
        table = source.add_table(rows=0, cols=2)
        for vs in [('项目', f'{year}年1—{month}月'), *[(a, literal(v)) for a,v in entries]]:
            for c,v in zip(table.add_row().cells,vs): c.text = v
    source.add_paragraph(f'历史快照：截至{year-2}年末，发行人资产总计为{literal(amount/3)}{measure}。')
    if transform == 'columns':
        for table in (original.tables[0], source.tables[0] if source.tables else None):
            if table is None: continue
            # A semantic column permutation, including its label column.
            for row in table._tbl.findall('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tr'):
                row.insert(0, row[-1])
    if transform == 'width':
        for doc in (original, source):
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        for p in cell.paragraphs:
                            p.text = ''.join(chr(ord(c)+0xfee0) if '0' <= c <= '9' else c for c in p.text)
        for answer in answers.values():
            answer['expected'] = ''.join(chr(ord(c)+0xfee0) if '0' <= c <= '9' else c for c in answer['expected'])
    if transform == 'ordinal':
        for doc in (original, source):
            for table in doc.tables:
                for row in table.rows[1:]: row.cells[0].text = '（一）' + row.cells[0].text
    data = {'baseline_path': 'original.docx', 'target': {'issuer_name': issuer, 'details': {
        'target_reporting_periods': [{'end': end}]}}, 'materials': []}
    return Fixture(original, source, wb, answers, data, 'R10')


def mechanisms(seed=9191, case='update'):
    """Orthogonal mechanisms, with answers calculated before the checker runs."""
    for root in ('R1', 'R2', 'R3', 'R4', 'R6', 'R7', 'R8', 'R9', 'R10'):
        fixture = generate(seed=seed, case=case)
        fixture.root_cause = root
        fixture.answers = {}
        doc, source = fixture.original, fixture.source
        rng = random.Random(seed)
        values = [Decimal(rng.randrange(17, 91)) for _ in range(3)]
        balance, allowance, prior = values
        main = {row[0].value: Decimal(str(row[2].value))
                for row in fixture.workbook.active.iter_rows(min_row=4)}
        pe = fixture.data['target']['details']['target_reporting_periods'][0]['end']
        year, month = int(pe[:4]), int(pe[5:7])
        date = f'{year}年{month}月末'
        if root in ('R1', 'R2', 'R4', 'R10'):
            for d in (doc, source):
                d.add_paragraph('发行人其他应收款按性质构成 单位：万元')
                t = d.add_table(rows=0, cols=4)
                for vs in [('项目', date, date, date), ('项目', '账面余额', '坏账准备', '账面价值'),
                           ('性质丙', str(balance), str(allowance), str(balance-allowance)),
                           ('合计', str(balance), str(allowance), str(balance-allowance))]:
                    for cell, text in zip(t.add_row().cells, vs): cell.text = text
                if d is doc:
                    for i, p in enumerate(c.paragraphs[0] for r in t.rows[2:] for c in r.cells[1:]):
                        p._p.set(TAG, f'cell-note-{i}')
                        fixture.answers[f'cell-note-{i}'] = {'expected': p.text, 'root': root}
            if root == 'R10':
                # The same literal value is zero / blank / dash in separate cells.
                for d in (doc, source):
                    t = d.tables[-1]
                    for c, value in zip(t.add_row().cells, ['其中：性质丁', '0', '', '—']): c.text = value
        else:
            literal = main['货币资金'] if root == 'R9' else main['资产总计']
            shown = literal if case == 'correct' and root in ('R6', 'R7', 'R9') else balance
            if root == 'R6':
                text = f'公司于{date}签发文件；截至{date}，发行人资产总计为{shown:.2f}万元。'
            elif root == 'R7':
                text = f'截至{date}，发行人资产总计为{shown:.2f}万元，较上年末增加{prior:.2f}万元，增幅为{allowance:.2f}%，占资产总计比例为100.00%。'
            elif root == 'R8':
                text = f'{year}年度，发行人投资收益为{balance:.2f}万元。'
            elif root == 'R9':
                text = f'截至{date}，发行人货币资金为{shown:.2f}万元。'
            else:
                text = f'截至{date}，发行人有息长期应付款为{balance:.2f}万元。'
            p = doc.add_paragraph(text); p._p.set(TAG, root)
            # Unsupported or ambiguous dependency evidence means preserve the
            # original, not guess a total. PR-specific tests later add decidable
            # positive cases with complete evidence.
            expected = text.replace(f'{shown:.2f}万元', f'{literal:,.2f}万元', 1) if root in ('R6', 'R7', 'R9') and case in ('update', 'correct') else text
            fixture.answers[root] = {'expected': expected, 'root': root}
        yield fixture
