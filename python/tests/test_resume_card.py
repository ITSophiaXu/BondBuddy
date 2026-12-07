import json
import os
import shlex
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_direct_worklist_safety as existing
from bondbuddy_file_authoring import continuation
from bondbuddy_file_authoring.direct_prepare import prepare, save
from bondbuddy_file_authoring.direct_worklist import load


class CommandCase(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"BB_DIRECT_RESUME_CARD":"1", "BB_DIRECT_READ_GUARD":"1", "PYTHONUTF8":"1"})
        env.start()
        self.addCleanup(env.stop)
        existing.PreparedBatchTests.setUp(self)

    def cli(self, *args, ok=True, text=False):
        helpers = Path(__file__).resolve().parents[1]
        run = subprocess.run([sys.executable, "-B", str(helpers / "bondbuddy_file_authoring/direct_batch.py"), *args],
            cwd=self.root, env={**os.environ,"PYTHONPATH":str(helpers)}, capture_output=True)
        self.assertEqual(run.returncode == 0, ok, (run.stderr + run.stdout)[:550])
        return run.stdout.decode("utf-8") if text else json.loads(run.stdout)


class ResumeCardTests(CommandCase):
    def test_six_states_derive_from_saved_files_across_processes(self):
        def card():
            content = self.cli("status", "--card", text=True)
            self.assertLessEqual(len(content.encode()), 2000)
            return json.loads(content)
        self.assertEqual(card()["next"], "read --next-batch")
        first = self.cli("read", "--next-batch", "--max-items", "1")
        item = first["items"][0]
        self.assertIn("apply --dry-run", card()["next"])
        self.assertIn(item["id"], card()["batch"]["no_disposition"])

        old = next(p["text"] for p in load(self.root,"scratch/direct-content.json")["paragraphs"] if p["loc"]=="docx/p/2")
        operation = {"location":"docx/p/2","old":old,"new":"截至2032年6月末，营业收入为19万元。"}
        plan = self.root / "scratch/edit-plan.json"
        save(plan, {"version":"direct-batch-v1","operations":[{**operation,"old":"不匹配"}]})
        self.cli("apply", "--dry-run", ok=False)
        self.assertIn("改计划", card()["next"])
        save(plan, {"version":"direct-batch-v1","operations":[operation]})
        self.assertIn("apply --dry-run", card()["next"])
        self.cli("apply", "--dry-run")
        self.assertEqual(card()["next"], "apply")
        self.cli("apply")
        self.assertIn("decide --file", card()["next"])
        clock = load(self.root,"scratch/.clock")
        save(self.root / "scratch/.clock",{**clock,"wrapup_at":(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()})
        self.assertIn("decide --rest pending", card()["next"])

    def test_resume_uses_the_same_named_plan_files_as_the_successful_dry_run(self):
        self.cli("read","--next-batch")
        first,second="自定义 计划.json","scratch/第二份计划.json"
        old=next(p["text"] for p in load(self.root,"scratch/direct-content.json")["paragraphs"] if p["loc"]=="docx/p/2")
        save(self.root/first,{"version":"direct-batch-v1","operations":[
            {"location":"docx/p/2","old":old,"new":"截至2032年6月末，营业收入为19万元。"}]})
        save(self.root/second,{"version":"direct-batch-v1","operations":[]})
        post="scratch/核验.py"
        (self.root/post).write_text("pass\n",encoding="utf-8")
        self.cli("apply","--plans",first,second,"--post",post,"--dry-run")
        card=self.cli("status","--card")
        self.assertEqual(shlex.split(card["next"]),["apply","--plans",first,second,"--post",post])
        self.assertEqual(card["plan"]["file"],first)
        self.cli(*shlex.split(card["next"]))
        self.assertIn("decide --file",self.cli("status","--card")["next"])

    def test_long_plan_argument_list_stays_bounded_without_pointing_at_the_default_plan(self):
        from bondbuddy_file_authoring.resume_card import plan_info
        self.cli("read","--next-batch")
        name="scratch/"+"自定义"*12+".json"
        save(self.root/name,{"version":"direct-batch-v1","operations":[]})
        plans=[name]*40
        digest,_=plan_info(self.root,plans)
        save(self.root/"scratch/.last-dry-run.json",{"at":datetime.now(timezone.utc).isoformat(),
            "plans":plans,"plan_sha256":digest,"ok":True,"codes":{}})
        raw=self.cli("status","--card",text=True)
        self.assertLessEqual(len(raw.encode()),2000)
        card=json.loads(raw)
        self.assertNotEqual(card["next"],"apply")
        self.assertEqual(card["plan"]["file_count"],40)

    def test_tool_status_does_not_depend_on_checkpoint_or_read_guard(self):
        with patch.dict(os.environ, {"BB_DIRECT_READ_GUARD":"0"}):
            self.data.update(version="codex-file-input-v1",input_hash="9"*64)
            save(self.root / "input.json",self.data)
            prepare(self.root)
            value = continuation.tool_status(self.root/"input.json")
        self.assertEqual(value["card"],"direct-resume-v1")
        self.assertEqual(value["next"],"read --next-batch")
