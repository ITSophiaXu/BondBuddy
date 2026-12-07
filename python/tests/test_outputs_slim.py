import json
from datetime import datetime, timedelta, timezone

from test_resume_card import CommandCase
from bondbuddy_file_authoring.direct_prepare import save
from bondbuddy_file_authoring.direct_worklist import load


class SlimOutputTests(CommandCase):
    def test_inventory_and_bounded_compact_check_help_and_receipts(self):
        summary=load(self.root,"scratch/update-inventory.json")
        self.assertNotIn("items",summary)
        self.assertTrue(load(self.root,"scratch/.inventory-full.json")["items"])
        self.assertLessEqual(len(self.cli("--help",text=True).splitlines()),40)
        self.assertLessEqual(len(self.cli("apply","--help",text=True).splitlines()),15)
        full=self.cli("check","--full",ok=False)
        compact=self.cli("check",ok=False,text=True)
        self.assertLessEqual(len(compact.encode()),4000)
        missing=next(i["ids"] for i in full["issues"] if i["code"]=="INVENTORY_UNRESOLVED")
        self.assertEqual(json.loads(compact)["counts"]["INVENTORY_UNRESOLVED"],len(missing))
        bad=[{"location":f"docx/p/{2000+i}","old":"内容","new":"新内容"} for i in range(250)]
        save(self.root/"scratch/edit-plan.json",{"version":"direct-batch-v1","operations":bad})
        value=self.cli("apply","--dry-run",ok=False,text=True)
        self.assertLessEqual(len(value.encode()),8000)
        slim=json.loads(value)
        self.assertEqual(slim["counts"]["BAD_LOCATION"],250)
        self.assertLessEqual(len(slim["first"]["BAD_LOCATION"]),10)
        self.assertEqual(len(self.cli("apply","--dry-run","--full",ok=False)["errors"]),250)

    def test_time_and_read_reminders_reset_after_commit(self):
        first=self.cli("read","--next-batch","--max-items","1")
        self.assertEqual(first["_status"]["batch_open"],len(first["items"]))
        path=self.root/"scratch/worklist-state.json"
        state=load(self.root,"scratch/worklist-state.json")
        state["last_commit_at"]=(datetime.now(timezone.utc)-timedelta(minutes=7)).isoformat()
        save(path,state)
        self.assertIn("reminder",self.cli("read","--next-batch")["_status"])
        state["last_commit_at"]=datetime.now(timezone.utc).isoformat()
        save(path,state)
        save(self.root/"scratch/.metrics.json",{"raw_reads":8,"bb_reads":2,"updated_at":datetime.now(timezone.utc).isoformat()})
        self.assertIn("reminder",self.cli("read","--next-batch")["_status"])
        committed=self.cli("decide","--rest","pending","--reason","需核对")
        self.assertEqual(committed["_status"]["reads_since_commit"],{"raw_reads":0,"bb_reads":0})
        self.assertNotIn("reminder",committed["_status"])
