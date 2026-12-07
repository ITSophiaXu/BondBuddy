"""Host-side review of a direct tracked document. Read only data from the model workspace."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from .check import package, resolve_revisions, stories
from .direct_prepare import AMOUNT, save
from .b4_diagnostics import B4Diagnostics
from .direct_unit_guard import UnitGuard, effective_mode
from .direct_worklist import Workspace, body, load, visible, within
from .docx_write import field_paragraphs, host_patch, writable
from .finance_checks import account_names, check_values
from .finance_ledger import safe_material
from .host_actions import mode
from .locmap import build_locmap, enumerate_locations, signature
from .period_terms import detect_old, explicit_old, terms
from .word_patch import PatchError, Patcher, q, serialized
from . import numfmt


SNAPSHOT = ("direct-profile.json","direct-content.json","ledger.json","update-inventory.json","host-plan.json",
            "worklist-state.json","apply-receipt.json","deletions.json","host-plan-report.json","shadow-rules.json")
from .finance_labels import RULEPACK

CHECKS = RULEPACK / "checks.yaml"


def structural_issues(nodes, lm, reasons, work):
    problems, missing_tables = [], set()
    valid_targets = {loc for loc,n in lm.clean.items() if loc in nodes and visible(n).strip() and signature(n)!=signature(nodes[loc])}
    for loc, n in nodes.items():
        if any(within(loc,t) for t in missing_tables):
            continue
        clean = lm.clean.get(loc)
        if not visible(n).strip() or clean is not None and visible(clean).strip():
            continue
        if n.tag == q("tbl"):
            missing_tables.add(loc)
        reason = reasons.get(loc) if isinstance(reasons,dict) else None
        try:
            work.validate_reason(loc,reason,visible(n),valid_targets,nodes)
        except ValueError:
            problems.append({"code":"UNJUSTIFIED_DELETION","loc":loc,"priority":"H"})
    return problems


def group_issues(work, nodes, lm):
    issues = []
    for group in work.groups:
        processed = []
        touched = False
        for m in group["members"]:
            changed = any(loc not in lm.clean or signature(nodes[loc])!=signature(lm.clean[loc])
                          for loc in m["locs"] if loc in nodes)
            touched |= changed
            d = work.state.get(m["id"],{})
            resolved_without_edit = d.get("disposition") in ("keep_historical","no_material","keep_no_material","not_material","explained")
            processed.append(changed or resolved_without_edit)
        if touched and not all(processed):
            issues.append({"code":"GROUP_INCOMPLETE","loc":group["id"],"members":group["members"],"priority":group["priority"]})
    return issues


def section_issues(profile, content, current):
    base, now = Counter(), Counter()
    for x in content["paragraphs"] + content["tables"]:
        loc = x["loc"]
        if x["section"]:
            before = x["text"] if "text" in x else "".join(c["text"] for r in x["rows"] for c in r)
            base[x["section"]] += len(before.strip())
            now[x["section"]] += len(current.get(loc, "").strip())
    issues=[]
    for s in profile["sections"]:
        denominator=base[s["id"]]
        fraction=(denominator-now[s["id"]])/max(1,denominator)
        if denominator and fraction >= (0.30 if s["protected"] else 0.60):
            issues.append({"code":"PROTECTED_SECTION_DELETED" if s["protected"] else "SECTION_MASS_DELETION",
                           "loc":s["loc"],"section":s["id"],"net":round(fraction,3),"priority":"H"})
    return issues


def obligation_issues(work, current):
    issues=[]
    for it in work.items.values():
        if it.get("obligation")!="O1" or it["applicable"]!="proven":
            continue
        facts=[f for f in it.get("facts",[]) if f["period"] == work.inventory.get("new_end")]
        matched=False
        for fact in facts:
            for loc,text in current.items():
                if not re.search("政府补助|政府补贴|财政补助|财政补贴",text):
                    continue
                from .finance_ledger import explicit_end
                from datetime import date
                if not any(explicit_end(fragment)==date.fromisoformat(fact["period"])
                           for fragment in re.findall(r"(?:19|20)[0-9]{2}年[^，。、；;：:]{0,20}",text)):
                    continue
                from decimal import Decimal
                amounts = re.findall(r"([0-9][0-9,.]*)\s*(百万元|亿元|万元|千元|元|%)",text)
                money = share = False
                for val,unit in amounts:
                    p = numfmt.parse(val)
                    if not p: continue
                    if unit=="%":
                        share |= fact["share_pct"] is not None and numfmt.close(p[0],Decimal(fact["share_pct"]),p[1].places)
                    else:
                        money |= numfmt.close(p[0],numfmt.convert(Decimal(fact["amount_yuan"]),"元",unit),p[1].places)
                if money and (share or fact["share_pct"] is None):
                    matched=True
        if not matched:
            issues.append({"code":"OBLIGATION_MISSING" if facts else "OBLIGATION_FACTS_UNCONFIRMED","id":it["id"],"loc":it["loc"],"priority":"H"})
    return issues


def collect_issues(work, content, profile, nodes, lm):
    cur={l:visible(n) for l,n in lm.clean.items()}
    cur.update({l:visible(n) for l,n in lm.inserted_text.items()})
    return (structural_issues(nodes,lm,load(work.root,"scratch/deletions.json",{}),work)
            + group_issues(work,nodes,lm) + section_issues(profile,content,cur) + check_values(work,content,cur)
            + obligation_issues(work,cur))


def inspect_work(work):
    _,_,base,lm=work.docs()
    pending = [i["id"] for i in work.items.values() if i["id"] not in work.state]
    issues=collect_issues(work, load(work.root,"scratch/direct-content.json"), load(work.root,"scratch/direct-profile.json"),
                          dict(enumerate_locations(base)),lm)
    if pending:
        issues.append({"code":"INVENTORY_UNRESOLVED","ids":pending})
    return {"ok":not issues,"issues":issues}


CHECK_MODE={"GROUP_INCOMPLETE":"GROUP_MIXED","BALANCE_SHEET_TOTAL_MISMATCH":"C3",
            "LATEST_PERIOD_STALE":"C5","PERIOD_VALUE_STALE":"C6","TABLE_PERIOD_VALUE_STALE":"TABLE_STALE",
            "TOTAL_ROW_MISMATCH":"C7","DERIVED_VALUE_MISMATCH":"C8"}


def revert_unit(lm, locs, author, report, *, include_before=False):
    """Reject the original blocks and the current author's interleaved insertions."""
    roots={loc for loc in locs if loc in lm.tracked}
    top=[loc for loc in lm.tracked if loc.count("/")==2]
    anchors=set(roots)
    if include_before:
        for i,k in enumerate(top):
            if k in roots:
                anchors.add(top[i-1] if i else None)
    for k in anchors:
        for node in lm.new_after.get(k,()):
            if node.getparent() is not None:
                report["reverted_insertions"].append({"after":k,"excerpt":visible(node)[:80]})
                node.getparent().remove(node)
    for loc in roots:
        if loc.count("/")>2 and "/".join(loc.split("/")[:3]) in roots:
            continue
        resolve_revisions(lm.tracked[loc],False,author)
    return anchors


def op_groups(ops):
    groups=defaultdict(list)
    for op in ops:
        groups[op["proof"].get("group") or op["proof"].get("table") or "/".join(op["location"].split("/")[:3])].append(op)
    return groups.values()


def repair(root, *, replay_unit_mode=None):
    """Repair a workspace. Replay tools may exercise a mode offline on a copy."""
    if replay_unit_mode not in (None, "off", "list_only", "revert"):
        raise ValueError("UNIT_REPLAY_MODE_INVALID")
    work=Workspace(root)
    input_doc=work.data
    author=input_doc["revision_author"]
    baseline=package(safe_material(root,input_doc["baseline_path"]))
    source=body(baseline)
    parts=package(work.output)
    doc=body(parts)
    initial_document=serialized(doc.getroottree().getroot())
    nodes=dict(enumerate_locations(source))
    profile=load(root,"scratch/direct-profile.json")
    content=load(root,"scratch/direct-content.json")
    checks=json.loads(CHECKS.read_text(encoding="utf-8"))
    manual={}
    report={"reverted_deletions":[],"reverted_edits":[],"reverted_insertions":[],"host_corrections":[],"explicitized":[],
            "locmap_failed":None,"shadow":{"b4_amount":[]},"invariants":{"failed":[]}}
    def flag(loc,reason,priority="M",ident=None):
        manual.setdefault((loc,reason),{"id":ident,"loc":loc,"reason":reason,"priority":priority or "M"})
    bad=set()
    b4 = B4Diagnostics()
    try:
        lm=build_locmap(doc,source,author)
    except ValueError as exc:
        report["locmap_failed"]=str(exc)
        lm=None
        bad.add("I2")
        flag("document",str(exc),"H")
    patcher=Patcher(doc.getroottree().getroot(),revision=True,author=author)
    terms_data=None
    try:
        terms_data=terms(input_doc)
    except ValueError:
        pass
    reasons=load(root,"scratch/deletions.json",{})
    unit_guard=UnitGuard(replay_unit_mode or effective_mode(checks),work,content,terms_data,reasons,nodes)
    submission_cache = "scratch/.unit-deletion-submission.json"
    retry_units = None
    if lm and unit_guard.mode == "revert":
        prior = load(root, submission_cache, {})
        binding = {"baseline": input_doc["baseline_sha256"], "author": author}
        submitted_hash = sha256(parts["word/document.xml"]).hexdigest()
        if prior.get("binding") == binding and submitted_hash in prior.get("documents", []):
            retry_units = [(unit, slot) for unit, slot in prior["units"]]
    # List the submitted deletions before legacy structural repair consumes a row.
    if lm:
        unit_guard.scan(lm, retry_units=retry_units)
    def owns_structural(loc):
        if unit_guard.mode != "revert" or loc.count("/") != 4:
            return False
        table_loc, row_index, _ = loc.rsplit("/", 2)
        return loc in unit_guard.owned or f"{table_loc}/r{row_index}" in unit_guard.owned
    reverted_anchors=set()
    if lm:
        for iteration in range(3):
            changed=False
            issues=structural_issues(nodes,lm,load(root,"scratch/deletions.json",{}),work)
            for hit in issues:
                loc=hit["loc"]
                if owns_structural(loc): continue
                node=lm.tracked[loc]
                # Row deletion markers live above their cells. Restoring a cell
                # in a deleted row requires restoring the enclosing table unit.
                if node.tag==q("tc") and node.getparent().find(q("trPr")+"/"+q("del")) is not None:
                    loc="/".join(loc.split("/")[:3])
                    node=lm.tracked[loc]
                if mode("B1")!="write": continue
                reverted_anchors.update(revert_unit(lm,[loc],author,report,include_before=True))
                report["reverted_deletions"].append(loc)
                flag(loc,"UNJUSTIFIED_DELETION_RESTORED","H")
                changed=True
            if changed:
                lm=build_locmap(doc,source,author)
            if unit_guard.mode == "revert" and unit_guard.apply(lm,patcher):
                changed=True
                lm=build_locmap(doc,source,author)
            reverting=any(m=="revert" for m in checks.values())
            for hit in collect_issues(work,content,profile,nodes,lm) if reverting else ():
                code=hit["code"]
                if checks.get(CHECK_MODE.get(code,code))!="revert":
                    continue
                if mode("B0" if code=="GROUP_INCOMPLETE" else "B3-revert")!="write":
                    continue
                if code=="GROUP_INCOMPLETE":
                    locs=[k for m in hit["members"] for k in m["locs"]]
                elif code in {"SECTION_MASS_DELETION","PROTECTED_SECTION_DELETED"}:
                    section=next(s for s in profile["sections"] if s["id"]==hit["section"])
                    start=int(section["loc"].split("/")[-1])
                    locs=[k for k in lm.tracked if k.count("/")==2 and start<=int(k.split("/")[2])<section["end"]]
                else:
                    locs=hit.get("group_locs") or [hit["loc"]]
                if not any(k in nodes and (k not in lm.clean or signature(nodes[k])!=signature(lm.clean[k])) for k in locs):
                    continue
                reverted_anchors.update(revert_unit(lm,locs,author,report))
                report["reverted_edits"].extend(locs)
                flag(hit["loc"],code,hit.get("priority","M"))
                changed=True
            if changed:
                lm=build_locmap(doc,source,author)
            fields=field_paragraphs(doc)
            for group in op_groups(work.ops):
                if all(visible(lm.clean.get(op["location"]))==op["new"] for op in group): continue
                if mode("B2")!="write": continue
                for op in group:
                    resolve_revisions(lm.tracked[op["location"]],False,author)
                blocked=any(writable(lm.tracked[o["location"]],fields,o["old"],o["new"]) or visible(lm.tracked[o["location"]])!=o["old"] for o in group)
                for op in group:
                    loc=op["location"]
                    if blocked: flag(loc,"HOST_GROUP_NOT_RESTORED","M")
                    else:
                        host_patch(patcher,lm.tracked[loc],op["old"],op["new"],"B2",fields)
                        report["host_corrections"].append(loc)
                changed |= not blocked
            if not changed: break
            lm=build_locmap(doc,source,author)
        labels=account_names()
        fields=field_paragraphs(doc)
        sections={s["id"]:s for s in profile["sections"]}
        for it in work.items.values():
            loc=it["loc"]
            if not (terms_data and it.get("has_amount") and it.get("relative") and loc in lm.clean):
                continue
            old=visible(nodes[loc])
            if visible(lm.clean[loc])!=old:
                b4.record(loc, "model_changed")
                continue
            defined=any("释义" in s for s in sections.get(it["section"],{}).get("path",[]))
            if not profile["applicability"]["host_rules"] or it.get("protected") or defined:
                why = "GLOSSARY" if defined else "PROTECTED_SECTION" if it.get("protected") else "HOST_RULES_UNVERIFIED"
                b4.record(loc, "excluded", why)
                flag(loc,"RELATIVE_TERM_NOT_REWRITTEN","H",it["id"])
                continue
            new,unresolved=explicit_old(old,terms_data,profile["definitions"],labels)
            if new!=old and mode("B4-period")=="write":
                try:
                    host_patch(patcher,lm.tracked[loc],old,new,"B4-period",fields)
                    report["explicitized"].append(loc)
                    b4.record(loc, "explicitized")
                    flag(loc,"RELATIVE_TERM_EXPLICITIZED","H",it["id"])
                except PatchError as e:
                    b4.record(loc, "refused", e.code)
                    flag(loc,e.code,"H",it["id"])
                    bad.add("I7")
            if unresolved:
                if loc not in b4.outcomes:
                    b4.record(loc, "excluded", "RELATIVE_TERM_SLOT")
                flag(loc,"RELATIVE_TERM_SLOT","H",it["id"])
        lm=build_locmap(doc,source,author)
        problems=collect_issues(work,content,profile,nodes,lm)
        for issue in problems:
            if issue["code"] == "UNJUSTIFIED_DELETION" and owns_structural(issue["loc"]): continue
            flag(issue["loc"],issue["code"],issue.get("priority","M"),issue.get("id"))
            if issue["code"] in {"UNJUSTIFIED_DELETION","SECTION_MASS_DELETION","PROTECTED_SECTION_DELETED"}:
                bad.add("I3")
            if issue["code"]=="GROUP_INCOMPLETE" or checks.get(CHECK_MODE.get(issue["code"],issue["code"]))=="revert":
                bad.add("I6")
        for group in op_groups(work.ops):
            if not any(all(visible(lm.clean.get(op["location"]))==op[side] for op in group) for side in ("old","new")):
                bad.add("I5")
        if any(lm.new_after.get(k) for k in reverted_anchors):
            bad.add("I4")
        claimed={it["loc"] for it in work.items.values()}
        if terms_data:
            for loc,node in lm.clean.items():
                if node.tag==q("tbl") or loc in claimed or any(within(loc,c) for c in claimed if c.startswith("docx/t/")):
                    continue
                if detect_old(visible(node),terms_data):
                    flag(loc,"RESIDUAL_OLD_PERIOD")
        parts["word/document.xml"]=serialized(doc.getroottree().getroot())
    unit_guard.finish(lm,report)
    titles = {s["id"]: " / ".join(s["path"]) for s in profile["sections"]}
    for row in report["unit_deletion_review"]:
        row["section_title"] = titles.get(row["section"], "")
    if unit_guard.failed:
        bad.add("I3")
    if stories(parts,False,author)!=stories(baseline,True):
        bad.add("I1")
    for insertion in report["reverted_insertions"]:
        flag(insertion["after"] or "document","UNJUSTIFIED_REPLACEMENT_RESTORED","H")
    for ident,it in work.items.items():
        d=work.state.get(ident,{})
        if not d or d.get("disposition")=="pending":
            flag(it["loc"],d.get("reason") or "UNRESOLVED",it.get("priority"),ident)
        elif d.get("disposition")=="changed" and (not lm or not any(
                k in nodes and (k not in lm.clean or signature(lm.clean[k])!=signature(nodes[k])) and
                (within(k,it["loc"]) or it["type"]=="obligation") for k in d.get("locs",[]))):
            flag(it["loc"],"CHANGE_UNVERIFIED",it.get("priority"),ident)
    report["manual_review"]=list(manual.values())
    report["invariants"]={"ok":not bad,"failed":sorted(bad)}
    original_text = ((loc, visible(node)) for loc, node in nodes.items() if node.tag in (q("p"), q("tc")))
    report["b4"], report["invariants"]["I7"] = b4.finish(
        original_text, lambda loc: visible(lm.clean.get(loc)) if lm else "",
        AMOUNT, {item["loc"] for item in work.items.values()}, "I7" in bad)
    by_id={m["id"] for m in manual.values() if m["id"]}
    total=sum(it["priority"] in ("M","L") for it in work.items.values())
    high=any(m["priority"]=="H" for m in manual.values())
    if unit_guard.mode == "revert":
        high |= any(e["priority"] == "H" for e in unit_guard.review.values())
    rest=sum(work.items[k]["priority"] in ("M","L") for k in by_id)
    report["completion"]="partial" if high or rest>0.1*max(1,total) or bad else "complete"
    report["worklist"]={"total":len(work.items),"pending":len(by_id),"resolved":len(work.items)-len(by_id)}
    if parts["word/document.xml"] != initial_document and lm is not None:
        if unit_guard.mode == "revert":
            # Bind a retry to the exact guarded document. Save before replacing
            # the DOCX so an interruption cannot turn a rescan into a fresh submission.
            ids = sorted(unit_guard.submitted_units, key=lambda x: (x[0], x[1] or 0))
            save(root / submission_cache, {"binding": binding, "units": ids,
                 "documents": [submitted_hash, sha256(parts["word/document.xml"]).hexdigest()]})
        with NamedTemporaryFile(dir=work.output.parent,delete=False) as f:
            tmp=Path(f.name)
        try:
            with ZipFile(work.output) as src, ZipFile(tmp,"w") as dest:
                dest.comment = src.comment
                for item in src.infolist():
                    dest.writestr(item, parts[item.filename])
            tmp.replace(work.output)
        finally:
            tmp.unlink(missing_ok=True)
    save(root/"scratch/guard.json",report)
    return {"completion":report["completion"],"pending":len(by_id),"invariants":report["invariants"]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("snapshot","repair"))
    p.add_argument("--root",type=Path,required=True)
    args=p.parse_args()
    root=args.root.resolve()
    if args.action=="snapshot":
        saved={name:load(root,"scratch/"+name,{}) for name in SNAPSHOT}
        if saved["update-inventory.json"].get("version") == "direct-inventory-summary-v1":
            saved["update-inventory.json"] = load(root,"scratch/.inventory-full.json")
        save(root/"scratch/direct-state.json",{"version":"direct-state-snapshot-v1","files":saved})
        result={"ok":True}
    else:
        result=repair(root)
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    main()
