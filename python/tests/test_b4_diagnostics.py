import re
import unittest

from bondbuddy_file_authoring.b4_diagnostics import B4Diagnostics


class B4DiagnosticTests(unittest.TestCase):
    def test_each_outcome_and_out_of_inventory_hit_has_a_location_and_legacy_i7_result(self):
        diagnostics = B4Diagnostics()
        original = {f"docx/p/{i}":"最近一期末，余额为7万元。" for i in range(6)}
        current = dict(original)
        current["docx/p/0"] = current["docx/p/1"] = "2030年6月末，余额为7万元。"
        diagnostics.record("docx/p/0", "explicitized")
        diagnostics.record("docx/p/1", "model_changed")
        diagnostics.record("docx/p/2", "refused", "PROTECTED_CONTENT")
        diagnostics.record("docx/p/3", "excluded", "RELATIVE_TERM_SLOT")
        b4,i7 = diagnostics.finish(original.items(),current.__getitem__,re.compile(r"\d万元"),set(list(original)[:5]),True)
        self.assertEqual(b4["candidates"],6)
        self.assertEqual(b4["states"],dict(model_changed=1,explicitized=1,refused={"PROTECTED_CONTENT":1},
                                          excluded={"RELATIVE_TERM_SLOT":1},unprocessed=2))
        self.assertFalse(i7["ok"])
        self.assertEqual([(h["loc"],h["term"],h["why"]) for h in i7["hits"]],
                         [("docx/p/2","最近一期末","PROTECTED_CONTENT"),("docx/p/4","最近一期末","NOT_SELECTED"),
                          ("docx/p/5","最近一期末","NOT_IN_INVENTORY")])
