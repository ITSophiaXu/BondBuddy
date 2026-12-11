import unittest

from scripts.eval.scorers.update import align
from scripts.eval.tests.test_update_sections import manuscript


LEFT = ('年度预算范围', ['年度草案由各部门共同核验编制。', '预算资金使用清单提交会议讨论。'])
RIGHT = ('交通设施运行', ['本年度的常规车辆检修已经完成。', '沿线各站负责保存调度工作记录。'])
SIMILAR = ('园区服务行业概况', ['上一年度收费合同已完成结算。', '新增项目已分别订立营业合同。'])
SOURCE = '园区服务规划概况'
DESTINATION = '园区服务行业概况介绍'
BODY = ['园区按照规划建设公共服务中心。', '建设计划安排对既有厂房进行检查。',
        '专项政策规定了租赁企业的申请条件。', '配套工作由园区服务管理部门统筹。']


def links(old_sections, new_sections):
    old = align._groups(manuscript(old_sections))
    new = align._groups(manuscript(new_sections))
    return {a[-1][0]: b[-1][0] for (_, a), (_, b) in align._sections(old, new).items() if len(a) == 2}


class RenamedSectionTest(unittest.TestCase):
    def test_ordered_unique_body_between_verified_neighbors_beats_a_closer_heading(self):
        before = manuscript([SIMILAR, LEFT, (SOURCE, BODY), RIGHT])
        after = manuscript([LEFT, (DESTINATION, BODY), RIGHT])
        output = align.compare_documents(before, after, target={})
        ids = {p['locator']['paragraph'] for p in before['paragraphs'] if p['text'] in BODY}
        expected = {p['locator']['paragraph'] for p in after['paragraphs'] if p['text'] in BODY}
        states = [r for r in output['observations'] if r['kind'] == 'sentence' and
                  (r.get('old_locator') or {}).get('paragraph') in ids]
        self.assertEqual(len(states), len(BODY))
        self.assertTrue(all(r['actual'] == 'unchanged' for r in states))
        self.assertEqual({r['new_locator']['paragraph'] for r in states}, expected)

    def test_copied_content_between_unrelated_topics_cannot_prove_a_rename(self):
        old = [LEFT, ('海洋生态采样', BODY), RIGHT]
        after = [LEFT, ('年度董事薪酬', BODY), RIGHT]
        self.assertNotEqual(links(old, after).get('海洋生态采样'), '年度董事薪酬')

    def test_split_body_cannot_take_a_single_destination(self):
        split = ['分开披露的建筑规范另行登记。']
        old = [SIMILAR, LEFT, (SOURCE, BODY + split), RIGHT]
        after = [LEFT, (DESTINATION, BODY), ('独立档案说明', split), RIGHT]
        self.assertNotEqual(links(old, after).get(SOURCE), DESTINATION)

    def test_merge_and_repeated_boilerplate_do_not_prove_a_single_source(self):
        extra = ['分开披露的建筑规范另行登记。']
        for independent, combined in [(extra, BODY + extra), (BODY[:1], BODY)]:
            with self.subTest(extra_count=len(combined)):
                old = [SIMILAR, LEFT, (SOURCE, BODY), ('独立档案说明', independent), RIGHT]
                after = [LEFT, (DESTINATION, combined), RIGHT]
                self.assertNotEqual(links(old, after).get(SOURCE), DESTINATION)

    def test_reversed_witnesses_or_missing_neighbor_do_not_override_the_title_match(self):
        for old, after in [([SIMILAR, LEFT, (SOURCE, BODY), RIGHT], [LEFT, (DESTINATION, BODY[::-1]), RIGHT]),
                           ([SIMILAR, LEFT, (SOURCE, BODY)], [LEFT, (DESTINATION, BODY)])]:
            with self.subTest(after_count=len(after)):
                self.assertNotEqual(links(old, after).get(SOURCE), DESTINATION)
