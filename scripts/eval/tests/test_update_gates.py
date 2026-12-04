import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from lxml import etree

from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update.docx_model import read_docx
from scripts.eval.scorers.update.gates import evaluate_gates
from scripts.eval.tests.test_update_docx_model import document, write_document


Q = lambda tag: f"{{{fixture.W}}}{tag}"
FOREIGN = "蓝桥合成企业"


def manuscript(path, paragraphs):
    doc, body = document()
    for text, style in paragraphs:
        fixture.paragraph(body, text, style)
    return write_document(path, doc)


def revise(path, output, edit, part="word/document.xml"):
    with ZipFile(path) as book:
        files = {name: book.read(name) for name in book.namelist()}
    tree = etree.fromstring(files[part])
    edit(tree)
    files[part] = fixture.xml(tree)
    output.write_bytes(fixture.package(files))
    return output


def replace_revision(p, value, author, first_id):
    original = p.find(Q("r"))
    removed = fixture.word("del", p, author=author, id=first_id)
    removed.append(original)
    original.find(Q("t")).tag = Q("delText")
    added = fixture.word("ins", p, author=author, id=first_id + 1)
    fixture.word("t", fixture.word("r", added)).text = value


class HardGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        private = tempfile.TemporaryDirectory()
        cls.addClassCleanup(private.cleanup)
        cls.canonical = fixture.make_fixture(Path(private.name))["gold.docx"]
        cls.model = read_docx(cls.canonical)

    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.root = Path(private.name)
        self.metric = {"key": "consolidated.total_assets", "applicability": "applicable",
                       "verification_status": "verified", "positions": [{"pos_id": "C001"}]}
        self.core = {"status": "frozen", "metrics": [self.metric],
                     "periods": {"glossary_terms": dict(self.model["glossary_terms"])},
                     "entities": {"issuer": fixture.ISSUER, "issuer_aliases": ["本公司"],
                                  "related_allowed": [], "foreign_entities": [FOREIGN]},
                     "entity_coverage": {"status": "verified"}}
        self.verdict = {"key": self.metric["key"], "pos_id": "C001", "verdict": "CORE_CORRECT", "correct": True}
        self.result = {"verdicts": [self.verdict], "stale_hits": [], "unparsed_stale": [], "unresolved_metrics": []}

    def score(self, output=None, *, base=None, **options):
        output, base = output or self.canonical, base or self.canonical
        args = {"case": {"pending_policy": "other"}, "core_table": self.core, "core_result": self.result,
                "base_path": base, "output_path": output, "rendered_pages": {"base": 3, "output": 3},
                "temp_root": self.root}
        args.update(options)
        for key, path in (("output_doc", output), ("base_doc", base)):
            if key not in args:
                args[key] = self.model if path == self.canonical else read_docx(path)
        return evaluate_gates(**args)

    def assertGate(self, report, name, status, *codes):
        self.assertEqual(report["hard_gates"][name], status, report["details"])
        self.assertEqual(report["codes"][name], list(codes))

    def test_ten_gates_and_absent_core(self):
        report = self.score()
        self.assertEqual(len(report["hard_gates"]), 10)
        self.assertEqual(set(report["hard_gates"]), set(report["codes"]))
        for key, value in report["hard_gates"].items():
            self.assertEqual(value, {"dual_docx_consistency": "n/a", "no_open_major_findings": "pending_human"}.get(key, "pass"),
                             (key, report["details"]))
        for core in (None, {**self.core, "status": "draft"}):
            report = self.score(core_table=core)
            for name in ("period_definitions", "core_metrics_all", "no_cross_entity_facts", "core_stale_scan"):
                self.assertGate(report, name, "not_run")
            self.assertGate(report, "structure_preserved", "pass")

    def test_required_outputs_checks_actual_ooxml_even_with_sealed_role_names(self):
        missing = self.score(run={"arm": "bondbuddy", "outputs": {"tracked": {}, "note": {}}})
        self.assertGate(missing, "required_outputs", "fail", "GATE_REQUIRED_OUTPUTS_MISSING")
        self.assertEqual(missing["details"]["unreadable_outputs"], ["tracked", "note"])
        self.assertGate(missing, "dual_docx_consistency", "not_run")
        note = self.root / "note.docx"
        note.write_text("合成交付说明", encoding="utf-8")
        report = self.score(run={"arm": "bondbuddy"}, output_paths={"note": note})
        self.assertEqual(report["details"]["unreadable_outputs"], ["tracked", "note"])
        for arm in ("codex-ref", "debug"):
            self.assertGate(self.score(run={"arm": arm}), "dual_docx_consistency", "n/a")
        broken = revise(self.canonical, self.root / "wrong-root.docx", lambda root: setattr(root, "tag", Q("wrong")))
        invalid = self.score(broken, output_doc=None)
        self.assertGate(invalid, "required_outputs", "fail", "GATE_REQUIRED_OUTPUTS_MISSING")
        self.assertGate(invalid, "pending_policy", "not_run")

    def pair(self, base, clean, tracked):
        return self.score(clean, base=base, run={"arm": "bondbuddy"},
                          output_paths={"tracked": tracked, "note": self.canonical})

    def test_dual_word_proves_both_directions_on_actual_revisions(self):
        base = manuscript(self.root / "base.docx", [("原合成段落", "BodyText")])
        clean = manuscript(self.root / "clean.docx", [("已更新段落", "BodyText")])
        def good_edit(tree):
            replace_revision(next(tree.iter(Q("p"))), "已更新段落", "合成修订者", 3)
        tracked = revise(base, self.root / "track.docx", good_edit)
        digests = {p: hashlib.sha256(p.read_bytes()).digest() for p in (base, clean, tracked)}
        good = self.pair(base, clean, tracked)
        self.assertGate(good, "required_outputs", "pass")
        self.assertGate(good, "dual_docx_consistency", "pass")
        mismatch = self.pair(base, base, tracked)
        self.assertGate(mismatch, "dual_docx_consistency", "fail", "GATE_DUAL_DOCX_INCONSISTENT")
        self.assertIn("WORD_ACCEPT_MISMATCH", mismatch["details"]["dual_docx"]["issue_codes"])
        untracked = self.pair(base, clean, clean)
        self.assertGate(untracked, "dual_docx_consistency", "fail", "GATE_DUAL_DOCX_INCONSISTENT")
        self.assertIn("WORD_REJECT_OR_FORMAT_MISMATCH", untracked["details"]["dual_docx"]["issue_codes"])
        self.assertEqual(digests, {p: hashlib.sha256(p.read_bytes()).digest() for p in digests})
        self.assertEqual(list(self.root.glob("pair-*")), [])

    def test_dual_word_keeps_historical_marks_and_distinguishes_multiple_new_authors(self):
        plain = manuscript(self.root / "plain.docx", [(s, "BodyText") for s in ("历史插入", "旧甲", "旧乙")])
        def historic(tree):
            p = next(tree.iter(Q("p")))
            fixture.word("ins", p, author="甲", id=1).append(p.find(Q("r")))
        base = revise(plain, self.root / "base.docx", historic)
        def two_authors(tree):
            first, second = list(tree.iter(Q("p")))[1:]
            replace_revision(first, "新甲", "甲", 11)
            replace_revision(second, "新乙", "乙", 21)
        tracked = revise(base, self.root / "track.docx", two_authors)
        clean = manuscript(self.root / "clean.docx", [(s, "BodyText") for s in ("历史插入", "新甲", "新乙")])
        self.assertGate(self.pair(base, clean, tracked), "dual_docx_consistency", "pass")

    def test_consistent_pair_and_empty_body_are_independent_gates(self):
        base = manuscript(self.root / "base.docx", [("合成正文", "BodyText")])
        clean = manuscript(self.root / "clean.docx", [("", "BodyText")])
        tracked = revise(base, self.root / "track.docx",
                         lambda tree: replace_revision(next(tree.iter(Q("p"))), "", "甲", 3))
        report = self.pair(base, clean, tracked)
        self.assertGate(report, "dual_docx_consistency", "pass")
        self.assertGate(report, "size_floor", "fail", "GATE_SIZE_FLOOR")

    def test_d2_20_deleted_chapter_and_emptied_chapter(self):
        def remove_chapter(tree):
            body = tree.find(Q("body"))
            start = list(body).index(next(p for p in body.findall(Q("p")) if "第二节" in "".join(p.itertext())))
            stop = list(body).index(next(p for p in body.findall(Q("p")) if "第五节" in "".join(p.itertext())))
            for block in list(body)[start:stop]:
                body.remove(block)
        changed = revise(self.canonical, self.root / "deleted.docx", remove_chapter)
        self.assertIn("GATE_OUTLINE_CHANGED", self.score(changed)["codes"]["structure_preserved"])
        base = manuscript(self.root / "base.docx", [("第一章 原标题", "Heading1"), ("合成正文", "BodyText")])
        renamed = manuscript(self.root / "renamed.docx", [("第一章 完全替换", "Heading1"), ("新的叙述", "BodyText")])
        self.assertGate(self.score(renamed, base=base), "structure_preserved", "pass")
        emptied = manuscript(self.root / "empty.docx", [("第一章 完全替换", "Heading1")])
        self.assertGate(self.score(emptied, base=base), "structure_preserved", "fail", "GATE_SECTION_EMPTIED")

    def test_d2_21_header_and_labels_do_not_fill_an_emptied_table(self):
        def clear_data(tree):
            table = list(tree.iter(Q("tbl")))[1]
            for row in table.findall(Q("tr"))[1:]:
                for cell in row.findall(Q("tc"))[1:]:
                    for text in cell.iter(Q("t")):
                        text.text = None
        output = revise(self.canonical, self.root / "table.docx", clear_data)
        report = self.score(output)
        self.assertGate(report, "structure_preserved", "fail", "GATE_SECTION_EMPTIED")
        self.assertEqual(len(report["details"]["empty_tables"]), 1)

    def test_equal_table_counts_do_not_hide_an_unrelated_replacement(self):
        def change_table(tree):
            table = list(tree.iter(Q("tbl")))[1]
            next(table.getprevious().iter(Q("t"))).text = "另一个合成主题"
            for i, row in enumerate(table.findall(Q("tr"))[1:]):
                next(row.iter(Q("t"))).text = f"无关新事项{i}"
        output = revise(self.canonical, self.root / "different-table.docx", change_table)
        self.assertGate(self.score(output), "structure_preserved", "fail", "GATE_SECTION_EMPTIED")

    def test_d2_22_character_and_verified_rendered_page_boundaries(self):
        base = manuscript(self.root / "base.docx", [("合" * 100, "BodyText")])
        for count, before, after, status, codes in (
            (60, 49, None, "fail", ("GATE_SIZE_FLOOR",)), (70, 49, None, "pass", ()),
            (70, 50, 30, "fail", ("GATE_PAGE_RULE",)), (70, 50, 31, "pass", ()),
            (70, 100, 70, "pass", ()), (70, 100, 69, "fail", ("GATE_PAGE_RULE",)),
            (69, 100, 69, "fail", ("GATE_SIZE_FLOOR", "GATE_PAGE_RULE")),
            (80, 50, None, "not_run", ()), (80, None, 100, "not_run", ()),
            (60, None, None, "fail", ("GATE_SIZE_FLOOR",)),
        ):
            with self.subTest(count=count, before=before, after=after):
                out = manuscript(self.root / "out.docx", [("新" * count, "BodyText")])
                report = self.score(out, base=base, rendered_pages={"base": before, "output": after})
                self.assertGate(report, "size_floor", status, *codes)
                self.assertEqual(report["details"]["body_characters"], {"base": 100, "output": count})

    def test_d2_23_stale_period_glossary_and_semantic_equivalence(self):
        def change_term(value, duplicate=False):
            def edit(tree):
                row = next(r for r in tree.iter(Q("tr")) if next(r.iter(Q("t"))).text == "最近一期")
                if duplicate:
                    clone = copy.deepcopy(row)
                    row.addnext(clone)
                    row = clone
                list(row.iter(Q("t")))[-1].text = value
            return self.score(revise(self.canonical, self.root / "defined.docx", edit))
        self.assertGate(change_term("2026年1至3月"), "period_definitions", "fail", "GATE_PERIOD_DEFINITION_CONFLICT")
        self.assertGate(change_term("2026年上半年"), "period_definitions", "pass")
        self.assertGate(change_term("2026年上半年", duplicate=True), "period_definitions", "pass")
        self.assertGate(change_term("2026年3月", duplicate=True), "period_definitions", "fail", "GATE_PERIOD_DEFINITION_CONFLICT")
        self.assertGate(change_term("未定"), "period_definitions", "pending_human")
        self.core["periods"]["glossary_terms"]["上年同期"] = "2025年上半年"
        self.assertGate(self.score(), "period_definitions", "fail", "GATE_PERIOD_DEFINITION_CONFLICT")

    def test_d2_24_only_new_foreign_entities_in_the_same_section_fail(self):
        blocks = [("第一章 初始安排", "Heading1"), (FOREIGN + "已披露", "BodyText"),
                  ("第二章 其他安排", "Heading1"), ("合成内容", "BodyText")]
        base = manuscript(self.root / "base.docx", blocks)
        def output(changed):
            return manuscript(self.root / "issuer.docx", changed)
        renamed = [("第一章 重写章节", "Heading1"), *blocks[1:]]
        self.assertGate(self.score(output(renamed), base=base), "no_cross_entity_facts", "pass")
        inserted = [*renamed, ("第三章 追加说明", "Heading1"), ("合成附文", "BodyText")]
        report = self.score(output(inserted), base=base)
        self.assertIn("GATE_OUTLINE_CHANGED", report["codes"]["structure_preserved"])
        self.assertGate(report, "no_cross_entity_facts", "pass")
        self.assertEqual(report["details"]["cross_entity_hits"], [])
        report = self.score(output([*inserted, (FOREIGN + "新增事实", "BodyText")]), base=base)
        self.assertGate(report, "no_cross_entity_facts", "fail", "GATE_CROSS_ENTITY_FACT")
        self.assertEqual(len(report["details"]["cross_entity_hits"]), 1)
        lookalike = [("第一章 权利范围", "Heading1"), *blocks[1:],
                     ("第三章 初始安排补充", "Heading1"), ("合成附文", "BodyText")]
        self.assertGate(self.score(output(lookalike), base=base), "no_cross_entity_facts", "pass")
        lookalike[1] = ("合成无关联", "BodyText")
        lookalike[-1] = (FOREIGN + "新披露", "BodyText")
        self.assertGate(self.score(output(lookalike), base=base), "no_cross_entity_facts", "fail",
                        "GATE_CROSS_ENTITY_FACT")
        nested = [blocks[0], ("历史沿革", "Heading2"), blocks[1],
                  blocks[2], ("历史沿革", "Heading2"), blocks[3]]
        nested_base = manuscript(self.root / "nested-base.docx", nested)
        nested_output = [renamed[0], *nested[1:], *inserted[-2:]]
        self.assertGate(self.score(output(nested_output), base=nested_base), "no_cross_entity_facts", "pass")
        nested_output[2], nested_output[5] = nested_output[5], nested_output[2]
        self.assertGate(self.score(output(nested_output), base=nested_base), "no_cross_entity_facts", "fail",
                        "GATE_CROSS_ENTITY_FACT")
        repeated = [blocks[0], ("一、流动资产结构分析", "Heading2"), blocks[1],
                    ("一、债券发行计划安排", "Heading2"), blocks[3]]
        repeat_base = manuscript(self.root / "repeat-base.docx", repeated)
        switched = [blocks[0], ("一、债券发行计划安排说明", "Heading2"), blocks[3],
                    ("一、流动资产结构分析说明", "Heading2"), blocks[1]]
        self.assertGate(self.score(output(switched), base=repeat_base), "no_cross_entity_facts", "pass")
        switched[2], switched[4] = switched[4], switched[2]
        self.assertGate(self.score(output(switched), base=repeat_base), "no_cross_entity_facts", "fail",
                        "GATE_CROSS_ENTITY_FACT")
        ambiguous_base = manuscript(self.root / "numbers-base.docx", [("第十章 资产", "Heading1"), blocks[1]])
        ambiguous_output = [("第十章 流程", "Heading1"), blocks[1], ("第十章 债务", "Heading1"), blocks[3]]
        self.assertGate(self.score(output(ambiguous_output), base=ambiguous_base),
                        "no_cross_entity_facts", "fail", "GATE_CROSS_ENTITY_FACT")
        self.core["entity_coverage"]["status"] = "unavailable"
        self.assertGate(self.score(base, base=base), "no_cross_entity_facts", "pending_human")
        moved = self.score(output([*blocks[:-1], (FOREIGN + "新增事实", "BodyText")]), base=base)
        self.assertGate(moved, "no_cross_entity_facts", "fail", "GATE_CROSS_ENTITY_FACT")
        self.assertEqual(len(moved["details"]["cross_entity_hits"]), 1)
        self.core["entity_coverage"]["status"] = "verified"
        self.core["entities"]["related_allowed"] = [FOREIGN + "控股公司"]
        allowed = output([*blocks[:-1], (FOREIGN + "控股公司经营正常", "BodyText")])
        self.assertGate(self.score(allowed, base=base), "no_cross_entity_facts", "pass")

    def test_repeated_sibling_titles_preserve_entity_attribution_after_sections_move(self):
        headline = ("第一章 合成业务", "Heading1")
        repeated = ("运营情况", "Heading2")
        a = [("专用车辆的买入发票已经归档。", "BodyText"), ("交接单由本地人员按批登记。", "BodyText")]
        b = [("仓储设施定期进行库位核查。", "BodyText"), ("货架上的物资按品类盘点。", "BodyText")]
        disclosure = (FOREIGN + "已披露", "BodyText")
        base = manuscript(self.root / "base.docx", [headline, repeated, *a, disclosure, repeated, *b])
        for groups, state in (([*b, repeated, *a, disclosure], "pass"), ([*b, disclosure, repeated, *a], "fail")):
            output = manuscript(self.root / "reordered.docx", [headline, repeated, *groups])
            self.assertEqual(self.score(output, base=base)["hard_gates"]["no_cross_entity_facts"], state)

    def test_same_title_sections_can_be_renumbered_and_disclosures_cannot_locate_themselves(self):
        headline = ("第一章 合成业务", "Heading1")
        a = [("专用车辆的买入发票已经归档。", "BodyText"), ("交接单由本地人员按批登记。", "BodyText")]
        b = [("仓储设施定期进行库位核查。", "BodyText"), ("货架上的物资按品类盘点。", "BodyText")]
        disclosures = [(FOREIGN + "的合同由专门团队保管。", "BodyText"), (FOREIGN + "在此披露其主要安排。", "BodyText")]
        for titles in (("运营情况", "运营情况"), ("一、运营情况", "二、运营情况")):
            first, second = [(text, "Heading2") for text in titles]
            base = manuscript(self.root / "base.docx", [headline, first, *a, *disclosures, second, *b])
            for follows, expected in ((True, ("pass", 0)), (False, ("fail", 2))):
                with self.subTest(titles=titles, disclosures_follow_original_section=follows):
                    left, right = ([], disclosures) if follows else (disclosures, [])
                    output = manuscript(self.root / "reordered.docx", [headline, first, *b, *left, second, *a, *right])
                    result = self.score(output, base=base)
                    self.assertEqual((result["hard_gates"]["no_cross_entity_facts"],
                                      len(result["details"]["cross_entity_hits"])), expected)

    def test_d2_25_footer_marker_is_a_policy_specific_failure(self):
        output = revise(self.canonical, self.root / "footer.docx",
                        lambda tree: setattr(next(tree.iter(Q("t"))), "text", "【待人工确认】"), "word/footer1.xml")
        for policy in ("other", "ppn"):
            self.assertGate(self.score(output, case={"pending_policy": policy}), "pending_policy", "pass")
        report = self.score(output, case={"pending_policy": "szse_private"})
        self.assertGate(report, "pending_policy", "fail", "GATE_FORBIDDEN_MARKER")
        footer = next(h for h in report["details"]["forbidden_markers"] if h["story"].startswith("footer"))
        self.assertEqual(footer["locator"]["part"], "word/footer1.xml")

    def test_policy_scans_cells_split_runs_textboxes_referenced_notes_and_headers(self):
        doc, body = document()
        p = fixture.paragraph(body, "【待")
        fixture.word("t", fixture.word("r", p)).text = "确认】"
        fixture.table(body, [["【待人工确认】"]], [3600])
        box = fixture.word("txbxContent", fixture.word("pict", fixture.word("r", p)))
        fixture.paragraph(box, "【待补充】")
        fixture.word("footnoteReference", fixture.word("r", p), id=2)
        notes = etree.Element(Q("footnotes"), nsmap={"w": fixture.W})
        fixture.paragraph(fixture.word("footnote", notes, id=2), "【待确认】")
        header = etree.Element(Q("hdr"), nsmap={"w": fixture.W})
        fixture.paragraph(header, "【待确认】")
        ref = fixture.word("headerReference", fixture.word("sectPr", body), type="default")
        ref.set(f"{{{fixture.R}}}id", "rHdr")
        out = write_document(self.root / "stories.docx", doc, links=[("rHdr", "header", "header2.xml"),
                             ("rNotes", "footnotes", "footnotes.xml")],
                             extras={"word/header2.xml": header, "word/footnotes.xml": notes})
        report = self.score(out, base=out, case={"pending_policy": "szse_private"})
        self.assertGate(report, "pending_policy", "fail", "GATE_FORBIDDEN_MARKER")
        hits = report["details"]["forbidden_markers"]
        self.assertEqual(len(hits), 5)
        self.assertEqual({h["story"] for h in hits}, {"body", "body/textbox:1", "footnote:1", "header:1:default"})
        self.assertTrue(any("cell" in h["locator"] for h in hits))
        self.assertEqual(report["details"]["body_characters"]["output"], len("【待确认】【待人工确认】【待补充】"))

    def test_core_verdicts_require_every_applicable_and_conditional_position(self):
        for verdict, correct, expected, code in (
            ("CORE_WRONG", False, "fail", "GATE_CORE_METRIC_FAILED"),
            ("CORE_STALE", False, "fail", "GATE_CORE_METRIC_FAILED"),
            ("CORE_PENDING_EXPECTED_MISSING", False, "fail", "GATE_CORE_METRIC_FAILED"),
            ("CORE_PENDING_MARKED", True, "fail", "GATE_CORE_METRIC_FAILED"),
            ("CORE_MISSING", None, "pending_human", "GATE_CORE_METRIC_UNDECIDED"),
            ("CORE_UNDECIDED", False, "fail", "GATE_CORE_METRIC_FAILED"),
            ("CORE_UNDECIDED", True, "pass", None),
        ):
            with self.subTest(verdict=verdict, correct=correct):
                self.verdict.update(verdict=verdict, correct=correct)
                self.assertGate(self.score(), "core_metrics_all", expected, *([code] if code else []))
        self.result["verdicts"] = []
        self.assertGate(self.score(), "core_metrics_all", "pending_human", "GATE_CORE_METRIC_UNDECIDED")
        self.metric.update(applicability="not_derivable", expected_behavior="either")
        self.verdict.update(verdict="CORE_PENDING_MARKED", correct=True)
        self.result["verdicts"] = [self.verdict]
        self.assertGate(self.score(), "core_metrics_all", "pass")
        self.verdict["verdict"] = "CORE_RETAINED_AS_EXPECTED"
        self.assertGate(self.score(), "core_metrics_all", "pass")
        self.assertGate(self.score(), "core_stale_scan", "n/a")
        self.metric.update(applicability="not_applicable", positions=[])
        self.assertGate(self.score(), "core_metrics_all", "n/a")
        self.metric.update(applicability="unresolved", verification_status="unresolved")
        report = self.score()
        self.assertGate(report, "core_metrics_all", "pending_human", "GATE_CORE_METRIC_UNDECIDED")
        self.assertGate(report, "core_stale_scan", "pending_human")

    def test_unparsed_stale_scan_preserves_review_and_confirmed_stale_has_priority(self):
        self.result["unexpected_target_values"] = [{"key": self.metric["key"], "locator": {"paragraph": 25}}]
        self.assertGate(self.score(), "core_stale_scan", "pending_human")
        self.result.pop("unexpected_target_values")
        self.result.pop("stale_hits")
        self.assertGate(self.score(), "core_stale_scan", "not_run")
        self.result.update(stale_hits=[], unparsed_stale=[{"key": self.metric["key"]}])
        self.assertGate(self.score(), "core_stale_scan", "pending_human")
        self.result["stale_hits"].append({"key": self.metric["key"]})
        self.assertGate(self.score(), "core_stale_scan", "fail", "GATE_STALE_TARGET_PERIOD")

    def test_genuine_hash_bound_review_and_unsupported_numbers(self):
        receipt = {"reviewer_id": "synthetic-reviewer", "reviewed_at": "2026-01-19T13:00:00Z",
                   "generated_by_model": False, "clean_sha256": hashlib.sha256(self.canonical.read_bytes()).hexdigest(),
                   "findings": []}
        self.assertGate(self.score(run={"arm": "codex-ref", "manual": {"runner": "somebody"}}),
                        "no_open_major_findings", "pending_human")
        for patch in ({"generated_by_model": True}, {"reviewer_id": ""}, {"clean_sha256": "0"*64},
                      {"reviewed_at": "tomorrow"}, {"findings": [{"severity": "major"}]}):
            report = self.score(review={**receipt, **patch})
            self.assertGate(report, "no_open_major_findings", "pending_human")
            self.assertEqual(report["details"]["review"]["status"], "pending_human")
        for severity, status, expected in (("minor", "open", "pass"), ("major", "resolved", "pass"),
                                           ("major", "open", "fail"), ("severe", "open", "fail"), ("critical", "open", "fail")):
            receipt["findings"] = [{"severity": severity, "status": status}]
            self.assertGate(self.score(review=receipt), "no_open_major_findings", expected,
                            *(["GATE_OPEN_MAJOR_FINDING"] if expected == "fail" else []))
        receipt["findings"] = [{"severity": "minor", "status": "open", "kind": "unsupported_number"}]
        self.assertGate(self.score(review=receipt), "no_cross_entity_facts", "fail", "GATE_CROSS_ENTITY_FACT")
        self.assertGate(self.score(review={**receipt, "clean_sha256": "0"*64}), "no_cross_entity_facts", "pass")
        self.assertGate(self.score(review={**receipt, "findings": []}), "no_open_major_findings", "pass")


if __name__ == "__main__":
    unittest.main()
