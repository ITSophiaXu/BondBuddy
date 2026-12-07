import unittest
from types import SimpleNamespace

import test_direct_worklist_safety as prepared_fixture


class TableEvidenceTests(unittest.TestCase):
    def test_prepared_table_and_both_cli_selectors_show_its_first_failed_condition(self):
        prepared_fixture.PreparedBatchTests.setUp(self)
        table, = [it for it in self.work.items.values() if it["type"]=="stale_table"]
        expected = table["host_reason"]
        self.assertTrue(expected.startswith("F1_"))
        item = self.work.read(SimpleNamespace(item=table["id"]))
        self.assertEqual(item["host_reason"],expected)
        batch = self.work.read(SimpleNamespace(item=None,next_batch=True,max_items=100,cursor=0))
        record, = [r for r in batch["items"] if r.get("item")==table["id"]]
        self.assertEqual(record["host_reason"],expected)
