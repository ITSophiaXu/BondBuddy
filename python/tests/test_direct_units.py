import ast
import csv
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree

import r0_synthetic_fixture as fixture
from bondbuddy_file_authoring import direct_units as units
from bondbuddy_file_authoring.check import resolve_revisions
from bondbuddy_file_authoring.period_terms import PeriodTerms
from bondbuddy_file_authoring.word_patch import q


def detect(before, after, kind="paragraph", ctx=None):
    return units.deleted_units(before, after, loc="docx/p/5", kind=kind, ctx=ctx)


class DirectUnitsTest(unittest.TestCase):
    def test_sentences_use_original_ranges(self):
        sentences = ['（1）“内含。与；”见《说明！》；', '（2）见（另列；注）！', '引文「好？」?', '另项;','末行\n', '结尾']
        text = ''.join(sentences)
        self.assertEqual([text[a:b] for a, b in units.split_sentences(text)], sentences)
        self.assertFalse(units.is_content('（注）。'))
        self.assertTrue(units.is_content('（1）。'))

    def test_skeleton_terms_values_and_offsets(self):
        d1, d2 = date(2025, 6, 30), date(2025, 9, 30)
        terms = PeriodTerms((d1,), (d2,), d1, d2, 'replace_latest')
        before = '最近一期末，２０２５年６月末金额 １，２３４．５０ 万元，占比３．０％。'
        after = '报告期末，2025年9月末金额2,001.75万元，占比4.5%。'
        old_sk, slots = units.skeleton(before, terms)
        self.assertEqual(old_sk, units.skeleton(after, terms)[0])
        self.assertEqual(old_sk.count('⟨T⟩'), 2)
        self.assertEqual(old_sk.count('⟨N⟩'), 2)
        self.assertEqual([before[s['start']:s['end']] for s in slots], ['１，２３４．５０', '３．０％'])
        self.assertNotIn('⟨T⟩', slots[0]['label'])
        self.assertLessEqual(len(slots[0]['label']), 8)

    def test_sentences_and_topics(self):
        keep = '公司继续经营。'
        old = '截至2025年6月末，发行人对外担保余额为5亿元。'
        self.assertEqual([u['unit'] for u in detect(keep + old, keep)], ['docx/p/5#s2'])
        self.assertEqual(detect(old, old.replace('6月末','9月末').replace('5亿元','8亿元')), [])
        self.assertEqual(detect(old, old.replace('对外担保','受限资产'))[0]['kind'], 'sentence')
        self.assertEqual(set(units.subjects('截至报告期末，本公司合计亿元')), set())
        topics = units.subjects('已获得银行授信，对外担保及抵押', row_label='其中：其他应收款', table_title='政府补助情况表')
        self.assertTrue({'授信','担保','受限资产','其他应收款','政府补助'}.issubset(topics))

    def test_numeric_slot_loss_keeps_paired_sentence_and_offsets(self):
        before = '稳定业务。报告期末，货币资金余额为12.30亿元，其中受限资金为2亿元。'
        after = '稳定业务。报告期末，货币资金余额为12.50亿元。'
        [lost] = detect(before, after)
        self.assertEqual((lost['unit'], lost['kind'], lost['value']), ('docx/p/5#s2n2', 'number', '2'))
        self.assertEqual(before[lost['start']:lost['end']], '2')
        self.assertEqual(before[lost['sentence_start']:lost['sentence_end']], lost['text'])
        self.assertEqual(after[lost['new_start']:lost['new_end']], lost['new'])
        self.assertEqual(detect(before, before.replace('12.30','12.50').replace('为2亿','为3亿')), [])
        self.assertEqual(detect(before, after + '受限资金为2.00亿元。'), [])
        self.assertEqual([u['value'] for u in detect(before, before.replace('为2亿','为[待补充]亿'))], ['2'])

    def test_verbatim_subsentence_merged_and_repeated(self):
        prefix = '货币资金情况。'
        old = prefix + '具体如下：'
        self.assertEqual(detect(old, '货币资金情况，具体如下：'), [])
        before = '本期授信不变。' * 2
        self.assertEqual(len(detect(before, '本期授信不变。')), 1)

    def test_income_period_after_year_suffix_is_not_a_value(self):
        for flow in ('2025年度1-6月','2025年度1—6月','2025年度1月至9月'):
            sk,slots=units.skeleton(flow+'收入为13万元。')
            self.assertEqual(sk, '⟨T⟩收入为⟨N⟩万元。')
            self.assertEqual([s['value'] for s in slots],['13'])

    def test_numeric_series_keeps_new_last_slot_across_conjunctions_and_sentence_splits(self):
        before = ('营业毛利润分别为30万元、20万元和12万元，毛利率分别为15%、9%及6%，'
                  '其中主营业务毛利润分别为10万元、8万元和4万元，主营业务毛利率分别为9%、7%和5%。')
        after = ('营业毛利润分别为30万元、20万元及16万元，毛利率分别为15%、9%和8%；'
                 '主营业务毛利润分别为10万元、8万元和6万元，主营业务毛利率分别为9%、7%和3%。')
        self.assertEqual(detect(before, after), [])
        incomplete = after.replace('、9%和8%', '、9%')
        self.assertIn('6%', [u['value'] for u in detect(before, incomplete)])

    def test_matched_comparative_slots_survive_direction_change(self):
        old = '2025年6月末，货币资金较上年度末减少113.50万元，降幅为17.65%，主要系银行存款减少。'
        new = '2025年9月末，货币资金较2024年末增加126.20万元，增幅20.06%。'
        self.assertEqual(detect(old, new), [])
        without_rate = '2025年9月末，货币资金较2024年末增加126.20万元，主要系银行存款增加。'
        self.assertEqual([u['value'] for u in detect(old, without_rate)], ['17.65%'])

    def test_latest_value_cannot_stand_in_for_two_historical_periods(self):
        before = ('最近两年及一期末，发行人的非流动负债余额分别为653.85万元、488.13万元和554.95万元，'
                  '占负债总额的比例分别为79.56%、54.51%和60.97%。')
        after = '截至2025年9月末，发行人非流动负债为572.46万元，占总负债的61.74%。'
        lost = detect(before, after)
        if any(u['kind'] == 'sentence' for u in lost):
            self.assertEqual([u['text'] for u in lost], [before])
        else:
            self.assertEqual({u['value'] for u in lost}, {'653.85', '488.13', '79.56%', '54.51%'})

    def test_expanded_account_labels_keep_their_amounts_and_percentage_denominator(self):
        old = '截至2031年6月末，发行人应收账款余额为11万元，其他应收款余额为17万元，合计占流动资产的比例为40%。'
        new = '截至2031年9月末，发行人合并口径应收账款为13万元、其他应收款为19万元，合计32万元，占同期流动资产80万元的41%。'
        self.assertEqual(detect(old, new), [])
        different_denominator = new.replace('同期流动资产', '同期总资产')
        self.assertIn('40%', [u['value'] for u in detect(old, different_denominator)])
        other_account = new.replace('其他应收款为', '存货为')
        self.assertIn('17', [u['value'] for u in detect(old, other_account)])
        gross = old.replace('应收账款余额', '应收账款账面余额')
        net = new.replace('应收账款为', '应收账款净额为')
        self.assertIn('11', [u['value'] for u in detect(gross, net)])
        scoped = old.replace('发行人', '母公司')
        self.assertIn('17', [u['value'] for u in detect(scoped, new)])
        same_labels = scoped.replace('母公司', '合并口径').replace('17万元', '18万元')
        self.assertIn('17', [u['value'] for u in detect(scoped, same_labels)])

    def test_pure_series_merged_with_another_disclosure(self):
        old = '报告期内，发行人营业外收入分别为12万元、24万元和29万元。'
        new = '2030年度、2031年度和2032年1-9月，发行人营业外收入分别为12万元、24万元及35万元，其中政府补助分别为4万元、7万元和8万元。'
        self.assertEqual(detect(old, new), [])
        self.assertTrue(detect(old + old, new))
        transfers = '报告期内，发行人其他收益分别为9万元、16万元和21万元。'
        merged = new.replace('其中政府补助分别为4万元、7万元和8万元', '其他收益分别为9万元、16万元和25万元')
        self.assertEqual(detect(old + transfers, merged), [])
        self.assertTrue(detect(old, new.replace('12万元、', '')))
        self.assertTrue(detect(old, new.replace('营业外收入', '其他收益')))
        for qualifier in ('，主要原因系政府补助增加', '，2032年1-6月财务报告未经审计'):
            self.assertTrue(detect(old.replace('。', qualifier + '。'), new))

    def test_audit_agent_and_shared_or_distinct_coordination_polarities(self):
        explicit = '2031年1-6月财务报告未经会计师事务所审计，发行人已披露该报告。'
        self.assertEqual([f['status'] for f in units.audit_qualifications(explicit)], ['未审计'])
        self.assertEqual([u['status'] for u in detect(explicit, explicit.replace('未经会计师事务所审计',''))],
                         ['未审计'])
        self.assertEqual([u.get('status') for u in detect('2025年1-6月财务报告未经会计师事务所审计。',
                                                         '2025年1-6月财务报告。')], ['未审计'])
        joint = '2031年上半年未经审计和审阅的财务报告已披露。'
        self.assertEqual([f['status'] for f in units.audit_qualifications(joint)], ['未审计','未审阅'])
        [missing] = detect(joint, joint.replace('和审阅',''))
        self.assertEqual((missing['unit'],missing['status']), ('docx/p/5#s1a2','未审阅'))
        self.assertIn('未经审计和审阅', missing['value'])
        different = joint.replace('未经审计和审阅','经会计师事务所审计但未经审阅')
        self.assertEqual([f['status'] for f in units.audit_qualifications(different)], ['已审计','未审阅'])
        for unrelated in ('若2031年上半年经会计师事务所审计，则另行披露。',
                          '2031年上半年的财务报告是否经会计师事务所审计？',
                          '尚不确定2031年上半年是否已经审计或审阅。',
                          '2031年上半年经审计和审阅的情况尚待核实。'):
            self.assertEqual(units.audit_qualifications(unrelated), [], unrelated)

    def test_cell_kinds(self):
        for blank in ('', '—', '/', '／', '[待补充]', '【待确认】', '××', '无', 'N/A'):
            with self.subTest(blank=blank):
                self.assertEqual([u['kind'] for u in detect('18.00', blank,'cell')], ['cell'])
        self.assertEqual(detect('18.00','15.50','cell'), [])
        self.assertEqual(detect('—','—','cell'), [])
        self.assertEqual(detect('赔偿义务未履行。','', 'cell')[0]['kind'], 'sentence')
        [lost] = detect('3.00（2.1%）', '3.50', 'cell')
        self.assertEqual((lost['kind'],lost['unit'],lost['value']), ('cell_number','docx/p/5','2.1%'))
        multi = detect('3.00（2.1%），折价12万元', '3.50', 'cell')
        self.assertEqual([(u['slot_idx'],u['value']) for u in multi], [(2,'2.1%'),(3,'12')])
        self.assertEqual(detect('2025年6月末','2025年9月末', 'cell'), [])

    def test_numeric_text_in_a_narrative_cell_does_not_hide_deleted_sentences(self):
        old = '债务人须提供足额抵押。授信额度为10亿元。'
        [lost] = detect(old, '授信额度为11亿元。', 'cell')
        self.assertEqual((lost['kind'],lost['text']), ('sentence','债务人须提供足额抵押。'))
        self.assertEqual(detect(old, old.replace('10','11'), 'cell'), [])
        before = '本期授信额度为10亿元，其中受限授信为2亿元。'
        [lost] = detect(before, '本期授信额度为11亿元。', 'cell')
        self.assertEqual((lost['kind'],lost['value']), ('number','2'))
        compound, = detect('10.00（2.0%）','11.00','cell')
        self.assertEqual(compound['kind'], 'cell_number')
        numbered = '1、债务人须提供足额抵押。授信额度为10亿元。'
        self.assertEqual([u['kind'] for u in detect(numbered, '授信额度为11亿元。','cell')], ['sentence'])

    def test_row_ownership_and_merges(self):
        def row(xml):
            return etree.fromstring(('<w:tr xmlns:w="' + fixture.NS + '">' + xml + '</w:tr>').encode())

        one = fixture.tc(fixture.dele('甲'))
        self.assertTrue(units.row_deleted(row(one + fixture.tc('')), fixture.A))
        self.assertFalse(units.row_deleted(row(one + fixture.tc(fixture.r('乙'))), fixture.A))
        self.assertFalse(units.row_deleted(row(fixture.tc(fixture.dele('甲',fixture.O))), fixture.A))
        merge = '<w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p/></w:tc>'
        mark = '<w:trPr><w:del w:author="BondBuddy"/></w:trPr>'
        self.assertFalse(units.row_deleted(row(mark + merge), fixture.A))
        self.assertTrue(units.row_deleted(row(mark + fixture.tc(fixture.r('甲'))), fixture.A))
        self.assertFalse(units.row_deleted(row(mark + fixture.tc(fixture.r('甲'))), fixture.O))

    def test_element_mapping(self):
        p = lambda text: ('p', text)
        t = lambda text: {'kind':'t','rows':[[text]]}
        base = [p('主营业务范围。'), p('法律争议事项。'), t('对外担保余额5'), p('货币资金12亿元。')]
        other = [p('新增释义。'), p('主营业务范围。'), p('对外担保余额5'), t('对外担保余额6'), p('货币资金13亿元。')]
        self.assertEqual(units.align_elements(base,other), {0:1,1:None,2:3,3:4})

    def test_large_document_under_ten_seconds(self):
        base = [('p', f'第{i}项 发行人货币资金余额为{i}万元。') for i in range(2000)]
        base.extend(('t', [['科目','2025年6月末','2024年末'],['货币资金',str(i),'20'],
                           ['其他应收款','10','5'],['长期借款','34','12']]) for i in range(300))
        other = list(base)
        other[800] = ('p', '第800项 发行人的货币资金余额为85万元。')
        other.insert(1700, ('p','被投资方说明。'))
        other[2200] = ('t', [['科目','2025年9月末','2024年末'],['货币资金','700','20'],
                             ['其他应收款金额','10','5'],['长期借款','34','12']])
        start = perf_counter()
        mapping = units.align_elements(base, other)
        for i,j in mapping.items():
            self.assertIsNotNone(j)
            if base[i][0] == 'p':
                units.deleted_units(base[i][1],other[j][1],loc=f'docx/p/{i}')
            else:
                for r,(old_row,new_row) in enumerate(zip(base[i][1],other[j][1],strict=True)):
                    for c,(before,after) in enumerate(zip(old_row,new_row,strict=True)):
                        units.deleted_units(before,after,loc=f'docx/t/{i}/{r}/{c}',kind='cell')
        self.assertEqual((mapping[800],mapping[1700],mapping[2299]), (800,1701,2300))
        self.assertLess(perf_counter()-start,10)

    def test_seven_fixture_rows_in_original_order(self):
        def views(node):
            out = []
            for accept in (False, True):
                root = deepcopy(node)
                resolve_revisions(root, accept, only_new=fixture.A)
                # Other authors' revisions are accepted in both projections.
                resolve_revisions(root, True)
                out.append(''.join(root.itertext(q('t'))))
            return out

        with tempfile.TemporaryDirectory() as tmp:
            with patch('sys.argv',['fixture','--out',tmp]):
                fixture.main()
            with (Path(tmp)/'expected.csv').open(encoding='utf-8-sig', newline='') as f:
                expected = [(r['unit'],r['kind']) for r in csv.DictReader(f)]
            with ZipFile(Path(tmp)/'fixture-tracked.docx') as z:
                body = etree.fromstring(z.read('word/document.xml')).find(q('body'))
            grouped = []
            for element in body:
                blocks = list(element.find(q('sdtContent'))) if element.tag == q('sdt') else [element]
                for block in blocks:
                    if block.tag == q('p'):
                        before,after = views(block)
                        if not before and after:
                            grouped[-1][2] += '\n'+after
                        else:
                            grouped.append(['p',before,after])
                    elif block.tag == q('tbl') and not all(units.row_is_inserted(tr,fixture.A) for tr in block.findall(q('tr'))):
                        grouped.append(['t',block,''])
            actual = []
            for i,(kind,old,new) in enumerate(grouped):
                if kind == 'p':
                    found = units.deleted_units(old,new,loc=f'docx/p/{i}')
                    actual.extend((u['unit'],u['kind']) for u in found)
                    continue
                for r,tr in enumerate(old.findall(q('tr'))):
                    if units.row_deleted(tr,fixture.A):
                        actual.append((f'docx/t/{i}/r{r}','row'))
                        continue
                    for c,tc in enumerate(tr.findall(q('tc'))):
                        found = units.deleted_units(*views(tc),loc=f'docx/t/{i}/{r}/{c}',kind='cell')
                        actual.extend((u['unit'],u['kind']) for u in found)
            self.assertEqual(actual, expected)

    def test_single_detector_implementation(self):
        root = Path(__file__).resolve().parents[2]
        for folder in (root/'python/bondbuddy_file_authoring',root/'scripts'):
            for path in folder.glob('*.py'):
                if path.name == 'direct_units.py':
                    continue
                defs = {n.name for n in ast.parse(path.read_text(encoding='utf-8-sig')).body if isinstance(n,ast.FunctionDef)}
                self.assertFalse(defs & {'split_sentences','skeleton','deleted_units'},path)
