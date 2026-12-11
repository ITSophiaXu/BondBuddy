import unittest

from scripts.eval.scorers.update import align
from scripts.eval.tests.test_update_sections import manuscript


class NumberedSectionTest(unittest.TestCase):
    def test_exact_visible_title_and_single_unique_body_survive_masked_reordering(self):
        river = '取水泵房的定期维护由水务检修班负责。'
        trees = '园林人员已经核验了苗圃树木的种植记录。'
        dated = [('设施24运行记录', [river]), ('设施25运行记录', [trees])]
        before, after = manuscript(dated), manuscript(dated[::-1])
        for doc in (before, after):
            for ordinal, heading in enumerate(doc['headings'][1:], 1):
                heading['text'] = f'{ordinal}、' + heading['text']
        result = align.compare_documents(before, after, target={})
        formatting = {(r['old_locator']['paragraph'], r['new_locator']['paragraph'])
                      for r in result['observations'] if r['kind'] == 'paragraph_format'}
        self.assertEqual(formatting, {(1, 1), (2, 4), (3, 5), (4, 2), (5, 3)})
        sentences = [r for r in result['observations'] if r['kind'] == 'sentence']
        self.assertEqual([r['actual'] for r in sentences], ['unchanged', 'unchanged'])

    def test_one_identical_paragraph_moved_to_other_numbered_section_remains_a_move(self):
        body = '取水泵房的定期维护由水务检修班负责。'
        before = manuscript([('设施24运行记录', [body]), ('设施25运行记录', [])])
        after = manuscript([('设施24运行记录', []), ('设施25运行记录', [body])])
        result = align.compare_documents(before, after, target={})
        self.assertCountEqual([r['actual'] for r in result['observations'] if r['kind'] == 'sentence'],
                              ['added', 'deleted'])

    def test_one_sibling_witness_cannot_be_borrowed_from_shared_boilerplate(self):
        body = '资料在项目年度检查完成之后统一归档备查。'
        dated = [('设施24运行记录', [body]), ('设施25运行记录', [body])]
        before, after = align._groups(manuscript(dated)), align._groups(manuscript(dated[::-1]))
        def bodies(groups):
            return (v['paragraphs'] for (_, path), v in groups.items() if len(path) == 2)
        masked = ['设施#运行记录'] * 2
        titles = [t for t, _ in dated]
        self.assertEqual(align.repeated_sibling_evidence(masked, masked, bodies(before), bodies(after),
                                                        full_titles=(titles, titles[::-1])), {})
