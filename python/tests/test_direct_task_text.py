import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TASK = ROOT / "python/bondbuddy_file_authoring/direct-task-v3.md"
RULES = ROOT / "knowledge/exchange-bonds"


class DirectTaskTextTest(unittest.TestCase):
    def test_missing_material_preserves_original(self):
        forbidden = ("不得直接写作本期事实", "未证实的结论不得写成肯定事实", "不能保留旧主体的肯定性表述", "保留有明确历史时点")
        for path in (TASK, RULES / "drafts/sse-private/README.md", RULES / "共通方法与差异.md", RULES / "冲突与未覆盖项.md"):
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                for phrase in forbidden:
                    self.assertNotIn(phrase, text)

    def test_prompt_is_period_independent_and_uses_prepared_work(self):
        text = TASK.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"[一二三四五六七八九十]+月|20\d{2}\s*年|三季度|上半年|半年度", text))
        for term in ("read --next-batch", "keep_no_material", "scratch/update-inventory.json"):
            self.assertIn(term, text)
