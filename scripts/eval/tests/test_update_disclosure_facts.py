import unittest

from scripts.eval.scorers.update.disclosure import review_reasons, surface_equivalent


class DisclosureSignalsTest(unittest.TestCase):
    def test_names_after_a_role_and_before_a_shared_appointment(self):
        examples = [
            ("发行人现任董事为张清、李清。", "发行人现任董事为张清、李青。"),
            ("签字人：张三和李清。", "签字人：张三和李青。"),
            ("签字人：张三先生、李清。", "签字人：张三先生、李青。"),
            ("董事名单：张清、李清以及周岩。", "董事名单：张清、李清以及周岑。"),
            ("张清、李清分别担任本公司董事。", "张青、李清分别担任本公司董事。"),
        ]
        for old, new in examples:
            with self.subTest(old=old):
                self.assertIn("person_name", review_reasons(old, new))
                self.assertIn("person_name", review_reasons(new, old))
        for old, new in [
                ("签字人：张三和李清。", "签字人：张三、李清。"),
                ("发行人现任董事为张清、李清，情况如下。", "发行人现任董事为张清、李清，具体见下文。")]:
            self.assertEqual(review_reasons(old, new), [])
        self.assertEqual(review_reasons("张三和李清", "张三、李清", "列标题：签字人"), [])
        self.assertNotIn("person_name", review_reasons("董事", "总经理", "列标题：姓名"))

    def test_negation_stays_with_its_disclosure_predicate_and_occurrence(self):
        examples = [
            ("发行人承担连带责任。", "发行人未承担连带责任。"),
            ("相关资产设有抵押。", "相关资产未设有抵押。"),
            ("甲未承担连带责任并设有抵押。", "甲承担连带责任并未设有抵押。"),
            ("甲方未承担连带责任，乙方承担连带责任。", "甲方承担连带责任，乙方未承担连带责任。"),
        ]
        for old, new in examples:
            with self.subTest(old=old):
                self.assertIn("polarity", review_reasons(old, new))
                self.assertIn("polarity", review_reasons(new, old))
        self.assertEqual(review_reasons("发行人未承担连带责任，详情如下。", "发行人未承担连带责任，详情见下文。"), [])

    def test_explicit_math_structure_changes_and_numeric_display_equivalence(self):
        examples = [
            ("计算结果为A/B。", "计算结果为A^B。"),
            ("偿债保障倍数=A/B。", "偿债保障倍数=A_B。"),
            ("计算公式为（A+B）/C", "计算公式为A+B/C"),
            ("偿债保障倍数=可用资金/偿债支出", "偿债保障倍数=偿债支出/可用资金"),
            ("A/B", "A^B"),
        ]
        for old, new in examples:
            with self.subTest(old=old):
                self.assertIn("formula_expression", review_reasons(old, new))
                self.assertIn("formula_expression", review_reasons(new, old))
        for old, new in [
                ("计算结果为A ÷ 1.00。", "计算结果为A/1。"),
                ("偿债保障倍数=1.00", "偿债保障倍数=1.0"),
                ("计算结果为A/B，情况如下。", "计算结果为A/B，有关情况如下。"),
                ("报告期=2024/06/30", "报告期=2024/09/30"),
                ("报告期=2024/01/01-2024/06/30", "报告期=2024/01/01-2024/09/30"),
                ("2024年1-6月", "2024年1-9月"),
                ("2024-06-30", "2024-09-30"),
                ("债项短期评级为A-1。", "债项短期评级为A-2。")]:
            with self.subTest(old=old):
                self.assertNotIn("formula_expression", review_reasons(old, new))

    def test_negated_obligations_and_appointment_name_lists(self):
        examples = [
            ("发行人承诺本期债券提供担保。", "发行人承诺本期债券不提供担保。", "polarity"),
            ("债券持有人可以要求回售。", "债券持有人不可以要求回售。", "polarity"),
            ("董事会聘任胡山为总经理。", "董事会聘任胡岩为总经理。", "person_name"),
            ("董事长由许强、刘岩共同担任。", "董事长由许强、刘明共同担任。", "person_name"),
            ("对甲提供担保，对乙不提供担保。", "对甲不提供担保，对乙提供担保。", "polarity"),
        ]
        for old, new, reason in examples:
            with self.subTest(old=old):
                self.assertIn(reason, review_reasons(old, new))
                self.assertIn(reason, review_reasons(new, old))
        for old, new in [
                ("董事长由许强、刘岩共同担任。", "董事长由许强与刘岩共同担任。"),
                ("董事会聘任胡山为总经理，下文作说明。", "董事会聘任胡山为总经理，具体见下文。")]:
            self.assertEqual(review_reasons(old, new), [])

    def test_local_person_field_wins_over_the_issuer_in_the_section_title(self):
        labels = "章节：发行人\n表题：发行人情况\n列标题：法定代表人"
        self.assertEqual(review_reasons("张清", "张青", labels), ["person_name"])

    def test_single_character_identity_change_in_body_and_short_cells(self):
        examples = [
            ("法定代表人为周岑。", "法定代表人为周岩。", "", "person_name"),
            ("周岑担任董事长。", "周岩担任董事长。", "", "person_name"),
            ("候选人由周岑和李青共同提名。", "候选人由周岩和李青共同提名。", "", "person_name"),
            ("鄢平", "鄢萍", "人员表 | 姓名", "person_name"),
            ("张立", "张力", "", "person_name"),
            ("An Li", "An Lin", "姓名", "person_name"),
            ("法定代表人：蕾昭。", "法定代表人：蕾照。", "", "person_name"),
            ("签字人：An Li。", "签字人：An Lin。", "", "person_name"),
            ("发行人为青岚建设有限公司。", "发行人为青蓝建设有限公司。", "", "organization_name"),
            ("联合主承销商为青岚银行。", "联合主承销商为青岑银行。", "", "organization_name"),
            ("青岚", "青蓝", "发行人名称", "organization_name"),
            (None, "青原会计师事务所", "", "organization_name"),
            ("星桥律所", None, "经办律师事务所", "organization_name"),
            ("青岚（南城）建设有限公司", "青岚（北城）建设有限公司", "", "organization_name"),
            ("河为设备有限公司", "海为设备有限公司", "", "organization_name"),
            ("发行人为A桥有限公司。", "发行人为Ａ桥有限公司。", "", "organization_name"),
            ("授权人为 Jet Qiao LLC。", "授权人为 Jett Qiao LLC。", "", "organization_name"),
        ]
        for old, new, context, reason in examples:
            with self.subTest(old=old, new=new):
                self.assertIn(reason, review_reasons(old, new, context))
                self.assertFalse(surface_equivalent(old, new))

    def test_registered_alias_is_checked_in_context_and_in_either_direction(self):
        entities = {"issuer": "青岚城建集团有限公司", "issuer_aliases": ["青岚城建"]}
        for old, new in (("债务由青岚城建承担。", "债务由青蓝城建承担。"),
                         ("债务由青蓝城建承担。", "债务由青岚城建承担。")):
            self.assertIn("organization_name", review_reasons(old, new, entities=entities))
        self.assertIn("organization_name", review_reasons("联系 Qiao Capital Partners", "联系 Qiao Capital Partner",
                                                         entities=["Qiao Capital Partners"]))
        self.assertIn("organization_name", review_reasons("青岚向岚山提供担保。", "岚山向青岚提供担保。",
                                                        entities=["青岚", "岚山"]))

    def test_roles_rating_grades_objects_and_polarity(self):
        examples = [
            ("李青担任董事长。", "李青担任监事。", "", "role"),
            ("2023年起任董事长。", "2024年起任董事长。", "", "role_period"),
            ("2023年7月", "2023年9月", "任职起始时间", "role_period"),
            ("王云是公司现任董事。", "王云是公司前任董事。", "", "role_period"),
            ("本期债券无评级。", "本期债券评级为 AA+。", "", "credit_rating"),
            ("本期债券评级为 AA+。", "本期债券评级为 AA。", "", "credit_rating"),
            ("主体信用等级为AA+。", "债项信用等级为AA+。", "", "credit_rating"),
            ("稳定", "负面", "评级展望", "credit_rating"),
            ("AA＋", "AA－", "", "credit_rating"),
            ("债项 AA+", "债项 A+", "", "credit_rating"),
            ("本期债券短期信用等级 A-1。", "本期债券短期信用等级 A-2。", "", "credit_rating"),
            ("一等", "二等", "评级结果", "credit_rating"),
            ("发行人未发生重大违约。", "发行人发生重大违约。", "", "polarity"),
            ("尚有偿债能力。", "已无偿债能力。", "", "polarity"),
            ("是", "否", "是否提供担保", "polarity"),
            ("净利率高于同行。", "净利率低于同行。", "", "polarity"),
            ("归母净利润同比上升。", "归母净利润同比下降。", "", "polarity"),
            ("应收款项余额较大。", "应收款项金额较大。", "", "financial_scope"),
            ("货币资金为合并口径。", "货币资金为母公司口径。", "", "financial_scope"),
            ("单位：万元", "单位：亿元", "", "financial_scope"),
        ]
        for old, new, context, expected in examples:
            with self.subTest(old=old, new=new):
                self.assertIn(expected, review_reasons(old, new, context))

    def test_ordinary_or_numeric_changes_do_not_inherit_surrounding_keywords(self):
        examples = [
            ("本公司披露的评级结果如下。", "本公司披露的评级结果如下所示。", ""),
            ("报告期内，青岚建设有限公司运营良好。", "报告期内，青岚建设有限公司运营平稳。", ""),
            ("青岚公司和青桥公司对此作了说明。", "青岚公司及青桥公司对此作了说明。", ""),
            ("董事长周岑表示，本公司将在下文详细介绍。", "董事长周岑表示，本公司将在下文介绍。", ""),
            ("评级为 AA+，具体情况如下。", "评级为 AA+，具体情况如下所示。", ""),
            ("发行人未发生违约，有关情况如下。", "发行人未发生违约，相关情况如下。", ""),
            ("1,090.5", "1,090.50", ""),
            ("营业收入为102万元。", "营业收入为105万元。", ""),
            ("2025年6月末", "2025年9月末", "营业收入"),
            ("截至2025年6月末，发行人应收款项金额为10万元。", "截至2025年9月末，发行人应收款项金额为12万元。", ""),
            ("A", "B", "产品分类"),
            ("报告期内，公司收入为10万元。董事长负责签字。", "报告期内，公司收入为20万元。董事长负责签字。", ""),
        ]
        for old, new, context in examples:
            with self.subTest(old=old, new=new):
                self.assertEqual(review_reasons(old, new, context), [])

    def test_surface_equivalence_only_accepts_limited_visible_forms(self):
        for old, new in (("经营平稳。", "  经营平稳。 "), ("甲\r\n乙", "甲\n乙"),
                         ("综上所述，公司运行平稳。", "综上，公司运行平稳。")):
            self.assertTrue(surface_equivalent(old, new))
        for old, new in ((None, ""), ("A B", "AB"), ("李 立", "李立"), ("鑫﨑", "鑫崎"),
                         ("A+", "A-"), ("甲有限责任公司", "甲有限公司"), ("额较大", "额很小")):
            self.assertFalse(surface_equivalent(old, new))

    def test_combined_changes_return_unique_deterministic_reasons(self):
        old = "董事长周岑披露，本期债券评级为AA，货币资金为合并口径。"
        new = "监事周岩披露，本期债券评级为B，货币资金为母公司口径。"
        reasons = review_reasons(old, new)
        self.assertTrue({"person_name", "role", "credit_rating", "financial_scope"} <= set(reasons))
        self.assertEqual(len(reasons), len(set(reasons)))
        self.assertEqual(review_reasons(new, old), reasons)


if __name__ == "__main__":
    unittest.main()
