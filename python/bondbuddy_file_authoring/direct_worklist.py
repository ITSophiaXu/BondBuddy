"""Batch editing against pinned original coordinates in a prepared direct workspace."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from . import numfmt, period_terms
from .check import package, resolve_revisions
from .direct_batch import InvalidPlan, MAX_OPERATIONS, _workspace_path
from .direct_prepare import save, sha
from .docx_write import field_paragraphs, host_patch
from .finance_ledger import cell_text, explicit_end
from .locmap import build_locmap, enumerate_locations, signature
from .word_patch import PatchError, Patcher, paragraph_text, q, serialized, xml


HOST = "scratch/host-plan.json"
RANK = "HML"
TRANSACTION = "scratch/.apply-transaction.json"


class DeletePeriodInWindow(ValueError):
    def __init__(self, end):
        super().__init__("DELETE_PERIOD_STILL_IN_WINDOW")
        self.hint = (f"被删内容属于原最近一期（{end}）。该期间是被目标期间替换，不是移出报告期："
                     "有本期材料的请更新；没有的保持原样，用 decide 记 keep_no_material。")


def load(root, name, default=None):
    p = _workspace_path(root, name)
    if not p.exists() and default is not None:
        return default
    if not p.is_file() or p.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("DIRECT_STATE_FILE_INVALID")
    return json.loads(p.read_text(encoding="utf-8-sig"))


@contextmanager
def locked(root):
    with (root / "scratch/.batch.lock").open("a+b") as f:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield


def body(parts):
    return xml(parts["word/document.xml"]).find(q("body"))


def visible(node):
    if node is None:
        return ""
    if node.tag == q("tbl"):
        return "\n".join(paragraph_text(p) for p in node.iter(q("p")))
    return cell_text(node)


def within(loc, parent):
    return loc == parent or loc.startswith(parent + "/")


def recover_commit(root):
    """The Word rename commits the batch. Finish its sidecars after a stop."""
    journal = _workspace_path(root, TRANSACTION)
    if not journal.is_file():
        return
    change = load(root, TRANSACTION)
    output = _workspace_path(root, "output/tracked.docx")
    if output.is_file() and sha256(output.read_bytes()).hexdigest() == change["receipt"]["digest"]:
        save(_workspace_path(root, "scratch/deletions.json"), change["deletions"])
        save(_workspace_path(root, "scratch/apply-receipt.json"), change["receipt"])
        if "worklist_state" in change:
            save(_workspace_path(root, "scratch/worklist-state.json"), change["worklist_state"])
        if "last_apply" in change:
            save(_workspace_path(root, "scratch/.last-apply.json"), change["last_apply"])
    journal.unlink()


def status(root, items, state):
    return worklist_progress(load(root,"scratch/.clock"), items, state, datetime.now(timezone.utc))


def worklist_progress(clock, items, state, now):
    done = {i for i, d in state.items() if d.get("disposition") != "pending"}
    return {"phase": "wrapup" if now >= datetime.fromisoformat(clock["wrapup_at"]) else "work",
            "elapsed_min": round((now-datetime.fromisoformat(clock["t0"])).total_seconds()/60, 2),
            "remaining_min": round(max(0,(datetime.fromisoformat(clock["model_deadline"])-now).total_seconds())/60, 2),
            "tier": clock["tier"], "inventory": {"resolved": len(done), "total": len(items)},
            "by_priority": {p: [sum(i["id"] in done for i in items if i["priority"] == p),
                                sum(i["priority"] == p for i in items)] for p in RANK}}


class Workspace:
    def __init__(self, root):
        self.root = root
        recover_commit(root)
        self.data = load(root, "input.json")
        self.inventory = load(root, "scratch/update-inventory.json")
        self.read_guard = self.inventory.get("version") == "direct-inventory-summary-v1"
        if self.read_guard:
            self.inventory = load(root, "scratch/.inventory-full.json")
        self.resume_enabled = load(root,"scratch/.clock",{}).get("resume_card",False)
        self.items = {i["id"]: i for i in self.inventory["items"]}
        self.state_doc = load(root, "scratch/worklist-state.json")
        self.state = self.state_doc["items"]
        self.ops = load(root, HOST)["operations"]
        self.groups = self.inventory["dependency_groups"]
        self.receipt = load(root, "scratch/apply-receipt.json", {})
        self.output = _workspace_path(root, "output/tracked.docx")
        self.ledger = None

    def facts(self):
        if self.ledger is None:
            self.ledger = load(self.root, "scratch/ledger.json")
        return self.ledger

    def source_locations(self):
        ledger = self.facts()
        return {r["loc"] for r in ledger["records"] + ledger.get("note_records", [])} | {
            f"{n['loc']}/{r}/{c}" for n in ledger["notes"] for r,row in enumerate(n["rows"]) for c,value in enumerate(row)
            if value.strip()} | {n["loc"] for n in ledger["notes"]}

    def docs(self):
        baseline = package(_workspace_path(self.root, self.data["baseline_path"]))
        parts = package(self.output) if self.output.is_file() else baseline
        document = xml(parts["word/document.xml"])
        original = body(baseline)
        return parts, document, original, build_locmap(document.find(q("body")), original, self.data["revision_author"])

    def evidence(self, it):
        return load(self.root, "scratch/"+it["evidence"]) if it.get("evidence") else {"id": it["id"], "baseline": {"loc": it["loc"]}}

    def statement_candidates(self, table):
        """Return material pointers and display-formatted values for model review."""
        from .finance_rules import Facts, f1
        if not table.get("issuer_statement") or not table.get("format") or not table.get("unit"):
            return {}
        old,new=self.inventory.get("old_end"),self.inventory.get("new_end")
        if not old or not new: return {}
        history=[c for c in table["columns"] if c["sub"]=="amount" and c["period"]!=old]
        body_rows=[{c["gc"]:c for c in r} for r in table["rows"][table["header_rows"]:]]
        facts=Facts(self.facts())
        suggestions={}
        for col in table["columns"]:
            if col["sub"]!="amount" or col["period"]!=old: continue
            display=[r[col["gc"]]["text"] for r in body_rows if col["gc"] in r]
            for r in body_rows:
                cell=r.get(col["gc"])
                if 0 not in r or not cell or not cell["text"].strip() or cell["span"]!=1: continue
                anchors=[(c["period"],r[c["gc"]]["text"]) for c in history if c["kind"]==col["kind"] and c["gc"] in r]
                value,proof=f1(r[0]["text"],table,anchors,new,facts,cell["text"],display)
                if value is not None and proof["kind"]==col["kind"]:
                    suggestions[cell["loc"]]={"new":value,"source":proof["loc"],"scope":proof["scope"],
                                              "unit":table["unit"],"period":new,"history":proof["history"]}
        return suggestions

    def disposition(self, d, receipt):
        it = self.items.get(d.get("id"))
        if not it:
            raise ValueError("ITEM_UNKNOWN")
        decision = d.get("disposition")
        if it["host"] == "final" and decision != "override":
            raise ValueError("FINAL_CELL_LOCKED")
        if decision == "changed":
            locs = d.get("locs", [])
            if not isinstance(locs,list) or not locs or any(loc not in receipt for loc in locs):
                raise ValueError("CHANGE_RECEIPT_MISSING")
            if it["type"] != "obligation" and not any(within(loc, it["loc"]) for loc in locs):
                raise ValueError("CHANGE_LOCATION_MISMATCH")
        elif decision in {"keep_no_material", "no_material"}:
            if not d.get("missing") and not d.get("searched"):
                raise ValueError("NO_MATERIAL_REASON_MISSING")
            pack = self.evidence(it)
            if pack.get("candidates") or pack.get("note_tables"):
                raise ValueError("NO_MATERIAL_REJECTED")
            if any("PDF" in r["code"] for r in self.facts()["unchecked"]):
                return {"id": it["id"], "disposition":"pending", "reason":"HOST_CANNOT_VERIFY_PDF"}
        elif decision == "keep_historical":
            if d.get("reason") not in {"EVENT_DATE","HISTORICAL_FACT","NOT_PERIOD_DATA"} or it["type"] in {
                    "stale_table", "table_add_period", "table_roll_window", "obligation"}:
                raise ValueError("HISTORICAL_REASON_INVALID")
        elif decision == "pending":
            if not isinstance(d.get("reason"),str) or not d["reason"].strip():
                raise ValueError("PENDING_REASON_MISSING")
        elif decision in {"explained","not_material"}:
            if it["type"] != "obligation" or it["obligation"] == "O1" or not d.get("reason") or not d.get("locs"):
                raise ValueError("OBLIGATION_REASON_INVALID")
            if not set(d["locs"]).issubset({p["loc"] for p in load(self.root,"scratch/direct-content.json")["paragraphs"] if p["text"]}):
                raise ValueError("OBLIGATION_LOCATION_INVALID")
        elif decision == "override":
            from decimal import Decimal
            op = next((o for o in self.ops if o["location"] == d.get("loc") and o["rule"] == "F1"),None)
            src = next((r for r in self.facts()["records"] if r["loc"] == d.get("material_loc")),None)
            if not op or not within(op["location"],it["loc"]) or not src:
                raise ValueError("OVERRIDE_NOT_IN_LEDGER")
            proof = op["proof"]
            for key, code in (("account","ACCOUNT"),("format","ACCOUNT"),("issuer","SCOPE"),("scope","SCOPE"),
                              ("kind","PERIOD"),("period","PERIOD")):
                if proof[key] != src[key] or src["restated"]:
                    raise ValueError("OVERRIDE_"+code)
            exemplar = numfmt.parse(op["new"])
            if not exemplar or exemplar[0] == "DASH" or proof["unit"] not in numfmt.POW:
                raise ValueError("OVERRIDE_UNIT")
            val = numfmt.convert(Decimal(src["value_yuan"]),"元",proof["unit"])*proof["sign"]
            if numfmt.render(val,exemplar[1],op["new"] if exemplar[0] == 0 else None) != d.get("new"):
                raise ValueError("OVERRIDE_VALUE")
        else:
            raise ValueError("DISPOSITION_UNKNOWN")
        return d

    def decide(self, file, rest, reason):
        if rest:
            decisions = [{"id": k, "disposition": "pending", "reason": reason} for k in self.items if k not in self.state]
        else:
            payload = load(self.root,file)
            if payload.get("version") != "direct-decide-v1" or not isinstance(payload.get("items"),list):
                raise ValueError("DECISION_FILE_INVALID")
            decisions = payload["items"]
        allowed = set()
        if self.output.is_file() and self.receipt.get("digest") == sha256(self.output.read_bytes()).hexdigest():
            if any(isinstance(d, dict) and d.get("disposition") == "changed" for d in decisions):
                _, _, original, lm = self.docs()
                before = dict(enumerate_locations(original))
                allowed = {loc for loc in self.receipt["locations"] if loc in before
                           and visible(before[loc]) != visible(lm.clean.get(loc))}
        accepted, rejected = [], []
        for d in decisions:
            try:
                result = self.disposition(d, allowed)
                self.state[d["id"]] = result
                accepted.append(d["id"])
            except (TypeError, ValueError, KeyError) as error:
                ident = d.get("id") if isinstance(d,dict) else None
                hint = self.evidence(self.items[ident]) if ident in self.items and str(error) == "NO_MATERIAL_REJECTED" else {}
                rejected.append({"id": ident,"code":str(error),"evidence":[r["loc"] for r in
                    (hint.get("candidates",[])+hint.get("note_tables",[]))[:5]]})
        if (self.read_guard or self.resume_enabled) and accepted:
            self.state_doc["last_commit_at"] = datetime.now(timezone.utc).isoformat()
        save(self.root / "scratch/worklist-state.json", self.state_doc)
        return {"ok": not rejected,"accepted":accepted,"rejected":rejected}

    def period_evidence(self, loc, nodes):
        """Only the locked original can establish the period of a deletion."""
        node = nodes.get(loc)
        if node is None:
            return ""
        if node.tag != q("tc"):
            return visible(node)
        # A physical cell may span several logical columns. Each must have
        # an identified original period header, including the last column.
        table_loc, row, col = loc.rsplit("/", 2)
        content = load(self.root, "scratch/direct-content.json")
        for table in content["tables"]:
            if table["loc"] == table_loc:
                cell = table["rows"][int(row)][int(col)]
                headers = {c["gc"]: c["header"] for c in table["columns"]}
                grid = range(cell["gc"], cell["gc"] + cell["span"])
                if all(gc in headers and headers[gc] in nodes for gc in grid):
                    return "、".join(visible(nodes[headers[gc]]) for gc in grid)
                break
        return ""

    def validate_reason(self, loc, reason, old, target_locs, nodes):
        kind = reason.get("kind") if isinstance(reason,dict) else None
        if kind == "material":
            if reason.get("loc") not in self.source_locations():
                raise ValueError("DELETE_EVIDENCE_NOT_FOUND")
        elif kind == "replaced_by":
            dest = reason.get("loc") or reason.get("location")
            sections = load(self.root,"scratch/direct-content.json")
            scope = {p["loc"]: p["section"] for p in sections["paragraphs"]+sections["tables"]}
            at = lambda s: scope.get("/".join(s.split("/")[:3]))
            if dest not in target_locs or loc == dest or at(loc) is None or at(loc) != at(dest):
                raise ValueError("DELETE_REPLACEMENT_NOT_FOUND")
        elif kind == "period_window":
            if os.environ.get("BB_DIRECT_PERIOD_WINDOW") != "v16":
                terms = period_terms.terms(self.data)
                evidence = self.period_evidence(loc, nodes)
                if not period_terms.period_window_ok(evidence, terms):
                    if period_terms.detect_old(evidence, terms) or period_terms.RELATIVE_TERMS.search(evidence):
                        raise DeletePeriodInWindow(terms.old_end)
                    raise ValueError("DELETE_PERIOD_STILL_IN_WINDOW")
                if (nodes[loc].tag == q("p") and old != evidence
                        and not period_terms.period_window_ok(old, terms)):
                    raise ValueError("DELETE_PERIOD_STILL_IN_WINDOW")
                return
            terms = self.data["target"]["details"]["target_reporting_periods"]
            periods = {v["end"] for v in terms}
            pieces = re.findall(r"(?:19|20)[0-9]{2}[^，。、；;及和]{0,20}",old)
            dates = [explicit_end(v) for v in pieces]
            if not dates or any(not v or v.isoformat() in periods for v in dates):
                raise ValueError("DELETE_PERIOD_STILL_IN_WINDOW")
        else:
            raise ValueError("DELETE_NEEDS_EVIDENCE")

    def apply(self, plans, dry, post):
        source = self.root
        stored = {op["location"]:op for op in self.ops}
        overrides = {d["loc"]:d for d in self.state.values() if d.get("disposition") == "override"}
        tagged, errors = [], []
        for plan_name in plans:
            plan = load(source,plan_name)
            if plan.get("version") != "direct-batch-v1" or not isinstance(plan.get("operations"),list):
                raise ValueError("BAD_PLAN")
            operations = list(plan["operations"])
            for gid in plan.get("use_prefill",[]):
                if not re.fullmatch("G[0-9]+",gid):
                    raise ValueError("PREFILL_UNKNOWN")
                operations.extend(load(source,f"scratch/prefill/{gid}.json")["operations"])
            tagged.extend((plan_name,o) for o in operations)
        if len(tagged) > MAX_OPERATIONS:
            raise ValueError("PLAN_TOO_LARGE")
        parts, doc, original, lm = self.docs()
        patcher = Patcher(doc,revision=True,author=self.data["revision_author"])
        fields = field_paragraphs(doc.find(q("body")))
        original_nodes = dict(enumerate_locations(original))
        target_locs = {o.get("location") for _,o in tagged if isinstance(o,dict) and isinstance(o.get("new"),str) and o["new"].strip()}
        changed, seen, reasons = set(), set(), {}
        for index,(name,op) in enumerate(tagged):
            loc = op.get("location") if isinstance(op,dict) else None
            try:
                if not isinstance(op,dict) or not {"old","new","location"} <= op.keys() <= {"old","new","location","sha","rule","proof","delete_reason"}:
                    raise ValueError("BAD_OPERATION")
                old,new = op["old"],op["new"]
                if not all(isinstance(s,str) and len(s)<=100_000 for s in (old,new)) or old == new:
                    raise ValueError("BAD_OPERATION")
                if loc in seen:
                    raise ValueError("DUPLICATE_LOCATION")
                seen.add(loc)
                if loc not in lm.tracked or lm.tracked[loc].tag not in {q("p"),q("tc")}:
                    raise ValueError("BAD_LOCATION")
                node = lm.tracked[loc]
                base = visible(original_nodes[loc])
                actual = visible(lm.clean.get(loc))
                if name == HOST and self.output.is_file() and actual == new:
                    continue
                if name != HOST and loc in stored and overrides.get(loc,{}).get("new") != new:
                    raise ValueError("FINAL_CELL_LOCKED")
                if old != actual or "sha" in op and sha(actual) != op["sha"]:
                    raise ValueError("SHA_MISMATCH" if "sha" in op else "OLD_MISMATCH")
                if old.strip() and not new.strip():
                    self.validate_reason(loc,op.get("delete_reason"),old,target_locs,original_nodes)
                    reasons[loc] = op["delete_reason"]
                if node.tag == q("tc") and (node.find(".//"+q("tbl")) is not None or any(
                        m.get(q("val"),"continue") == "continue" for m in node.findall(q("tcPr")+"/"+q("vMerge")))):
                    raise ValueError("NONWRITABLE_CELL")
                if actual != base:
                    resolve_revisions(node,False,self.data["revision_author"])
                if name == HOST:
                    host_patch(patcher,node,base,new,op["rule"],fields)
                elif new != base:
                    patcher.patch(node,base,new)
                if new != base:
                    changed.add(loc)
            except (ValueError,TypeError,KeyError) as e:
                errors.append({"i":index,"location":loc,"plan":name,"code":e.code if isinstance(e,PatchError) else str(e),
                               "hint":e.hint if isinstance(e,DeletePeriodInWindow) else str(e)})
        for group in self.groups:
            touched = [any(within(l,k) for k in m["locs"] for l in changed) for m in group["members"]]
            if any(touched):
                missing = [m["id"] for m,edit in zip(group["members"],touched) if not edit and
                           self.state.get(m["id"],{}).get("disposition","pending") == "pending"]
                if missing:
                    errors.append({"code":"GROUP_INCOMPLETE","hint":group["id"],"missing":missing})
        if errors:
            raise InvalidPlan(len(tagged),errors)
        if dry:
            return {"ok":True,"checked":len(tagged),"dry_run":True}
        self.output.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.output.parent) as temp:
            staged = Path(temp)/"tracked.docx"
            parts["word/document.xml"] = serialized(doc)
            with ZipFile(staged,"w",compression=ZIP_DEFLATED) as z:
                for key,value in parts.items():
                    z.writestr(key,value)
            if post:
                script = _workspace_path(source,post)
                if not script.is_relative_to(source/"scratch") or script.suffix != ".py" or not script.is_file():
                    raise ValueError("POST_SCRIPT_INVALID")
                subprocess.run([sys.executable,str(script),"--docx",str(staged)],cwd=source,check=True,timeout=120)
                from .direct_guard import structural_issues
                from .check import stories
                post_parts = package(staged)
                post_map = build_locmap(body(post_parts),original,self.data["revision_author"])
                registered = load(source,"scratch/deletions.json",{})
                if structural_issues(original_nodes,post_map,registered,self) or stories(post_parts,False,self.data["revision_author"]) != stories(package(_workspace_path(source,self.data["baseline_path"])),True):
                    raise ValueError("UNJUSTIFIED_DELETION")
                changed.update(loc for loc,n in original_nodes.items() if loc not in post_map.clean or signature(n)!=signature(post_map.clean[loc]))
                for g in self.groups:
                    marks = [any(within(l,k) for l in changed for k in m["locs"]) or self.state.get(m["id"],{}).get("disposition","pending") != "pending" for m in g["members"]]
                    if any(marks) and not all(marks):
                        raise ValueError("GROUP_INCOMPLETE")
            digest = sha256(staged.read_bytes()).hexdigest()
            old_reasons = load(source,"scratch/deletions.json",{})
            old_reasons.update(reasons)
            receipt = {"digest":digest,"locations":sorted(changed)}
            change = {"receipt":receipt,"deletions":old_reasons}
            if self.read_guard or self.resume_enabled:
                from .resume_card import plan_info
                at = datetime.now(timezone.utc).isoformat()
                self.state_doc["last_commit_at"] = at
                change["worklist_state"] = self.state_doc
                if self.resume_enabled and plans != [HOST]:
                    plan_hash, _ = plan_info(source,plans,post)
                    change["last_apply"] = {"at":at,"plans":plans,"post":post,"plan_sha256":plan_hash,
                                            "location_count":len(receipt["locations"])}
            save(source / TRANSACTION, change)
            staged.replace(self.output)
        recover_commit(source)
        self.receipt = receipt
        return {"ok":True,"checked":len(tagged),"locations":sorted(changed),"digest":digest}

    def read(self, args):
        content = load(self.root, "scratch/direct-content.json")
        if args.item:
            if args.item not in self.items:
                raise ValueError("ITEM_UNKNOWN")
            return self.evidence(self.items[args.item])
        if args.next_batch:
            pending = [self.items[k] for k in load(self.root,"scratch/ordered.json")["ids"] if k not in self.state]
            if status(self.root,self.items.values(),self.state)["phase"] == "wrapup":
                touched = set(self.receipt.get("locations",()))
                started = {g["id"] for g in self.groups if any(within(loc,k) for m in g["members"] for k in m["locs"] for loc in touched)}
                pending = [it for it in pending if it.get("group") in started]
            grouped = {}
            for it in pending:
                grouped.setdefault(it.get("group",it["id"]),[]).append(it)
            rows = []
            for group in grouped.values():
                if rows and len(rows)+len(group)>args.max_items:
                    break
                rows.extend(dict(item=i["id"],priority=i["priority"],group=i.get("group"),type=i["type"],**self.evidence(i)) for i in group)
                if len(rows)>=args.max_items:
                    break
            if self.resume_enabled or self.read_guard:
                result = page(rows,args.cursor,identify_item=True)
                ids = list(dict.fromkeys(row["item"] for row in result["items"]))
                prior = load(self.root,"scratch/.batch.json",{})
                at = datetime.now(timezone.utc).isoformat()
                save(self.root/"scratch/.batch.json",{"items":ids,"read_at":at,
                     "opened_at":prior.get("opened_at",at) if ids == prior.get("items") else at})
                return result
            return page(rows,args.cursor)
        if args.material:
            ledger = self.facts()
            if args.table:
                loc = args.material+"/t/"+args.table.lstrip("t")
                note = next((n for n in ledger["notes"] if n["loc"]==loc),None)
                if not note: raise ValueError("NOTE_TABLE_UNKNOWN")
                return dict(page([{"row":i,"values":r} for i,r in enumerate(note["rows"])],args.cursor),
                            table={k:v for k,v in note.items() if k != "rows"})
            return page([r for r in ledger["records"] if r["material"]==args.material and r["sheet"]==args.sheet],args.cursor)
        if args.table:
            t = next((t for t in content["tables"] if t["id"]==args.table),None)
            if not t: raise ValueError("TABLE_UNKNOWN")
            _,_,_,lm=self.docs()
            suggested=self.statement_candidates(t)
            cells=[current_record(c,lm) for row in t["rows"] for c in row]
            for c in cells:
                if c["loc"] in suggested: c["candidate"]=suggested[c["loc"]]
            return dict(page(cells,args.cursor),
                        table={k:v for k,v in t.items() if k!="rows"})
        if args.section:
            _,_,_,lm=self.docs()
            rows = [current_record(p,lm) for p in content["paragraphs"] if p["section"]==args.section]
            rows.extend({"table":t["id"],"caption":t["caption"],"rows":len(t["rows"])} for t in content["tables"] if t["section"]==args.section)
            return page(rows,args.cursor)
        if args.loc:
            locs=args.loc.split(",")
            if len(locs)>60: raise ValueError("LOCATION_LIMIT")
            _,_,_,lm=self.docs()
            return page([{"loc":l,"text":visible(lm.clean.get(l)),"sha":sha(visible(lm.clean.get(l)))} for l in locs if l in lm.tracked],args.cursor)
        return {"tables":[{"id":t["id"],"caption":t["caption"]} for t in content["tables"]]}


def current_record(record,lm):
    text = visible(lm.clean.get(record["loc"]))
    return dict(record,text=text,sha=sha(text))


def page(rows, cursor, budget=22_000, *, identify_item=False):
    flat = []
    for row in rows:
        encoded = json.dumps(row,ensure_ascii=False,separators=(",",":"))
        if len(encoded.encode("utf-8")) <= budget-500:
            flat.append(row)
        else:
            identity = {"item":row["item"]} if identify_item else {}
            flat.extend({**identity,"truncated":True,"part":n//4000,"text":encoded[n:n+4000]} for n in range(0,len(encoded),4000))
    result,size=[],0
    if cursor<0 or cursor>len(flat):
        raise ValueError("CURSOR_INVALID")
    for row in flat[cursor:]:
        cost=len(json.dumps(row,ensure_ascii=False).encode("utf-8"))+2
        if result and size+cost>budget: break
        result.append(row)
        size+=cost
    end=cursor+len(result)
    return {"items":result,"next_cursor":end if end<len(flat) else None}
