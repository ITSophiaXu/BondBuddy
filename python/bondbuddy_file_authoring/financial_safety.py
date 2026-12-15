"""Evidence permissions for financial writes; retention is never financial proof.

This module does not call a model. Missing source facts cannot authorize replacing
an existing amount. Old frozen plans remain readable and fail closed for writes.
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from decimal import Decimal, InvalidOperation

from .word_patch import q, paragraph_text


def correction_evidence(plan, position):
    source=position.get("source") or {}
    if not source or position.get("action") not in {"update","insert"}:
        return False,"financial_source_unavailable"
    # Formula/ratio dependencies require their own independently verified proof.
    if source.get("source") in {"project_formula","composition_ratio","narrative_ratio"}:
        return False,"financial_derivation_unverified"
    if not source.get("source") or not source.get("location"):
        return False,"financial_source_locator_missing"
    candidates=[f for f in plan.get("source_facts",[]) if
        f.get("source")==source["source"] and f.get("location")==source["location"] and
        f.get("account")==position.get("account") and f.get("scope")==position.get("scope") and
        f.get("period")==position.get("period") and
        (not position.get("start") or f.get("start")==position["start"]) ]
    try:
        candidates=[f for f in candidates if Decimal(str(f.get("value")))==Decimal(str(position.get("expected")))]
    except (InvalidOperation,TypeError,ValueError):
        return False,"financial_source_value_invalid"
    if len(candidates)!=1:
        return False,"financial_source_binding_unverified"
    fact=candidates[0]
    proof=fact.get("scope_proof") or {}
    if proof.get("scope")!=fact.get("scope") or proof.get("kind") not in {
        "explicit_title","section_heading","column_header","note_references","statement_group","adjacent_continuation",
        "corroborated_comparative","marked_continuation","equity_projection"}:
        return False,"financial_source_scope_unverified"
    if fact.get("blocked") or fact.get("extraction_status") in {"uncertain","conflict","ocr_unverified"}:
        return False,"financial_source_conflict_or_uncertain"
    # Main statement literals are the initial automatic correction boundary.
    if fact.get("family") not in {"balance","income","cash"} or fact.get("priority")!=100:
        return False,"financial_source_basis_unverified"
    from .financial_consistency import agrees
    peers=[f for f in plan.get("source_facts",[]) if
        f.get("account")==position.get("account") and f.get("scope")==position.get("scope") and
        f.get("period")==position.get("period") and f.get("start")==fact.get("start")]
    try:
        if any(f.get("blocked") or not agrees(f,fact) for f in peers):
            return False,"financial_source_conflict_or_uncertain"
    except (InvalidOperation,TypeError,ValueError):
        return False,"financial_source_value_invalid"
    return True,"source_literal_verified"


def classify_evidence(plan, positions):
    result=[]
    for original in positions:
        p=dict(original)
        allowed,reason=correction_evidence(plan,p)
        p["writeback_eligible"]=allowed
        p["writeback_reason"]=reason
        # A baseline match proves preservation, not correctness against materials.
        if p.get("action")=="retain" and not p.get("source") and not p.get("reason")=="financial_constraint_preserved" and p.get("verdict") in {"correct","wrong","missing"}:
            p["comparison_verdict"]=p["verdict"]
            p["verdict"]="unresolved"
            p["reason"]="baseline_retained_unverified"
        elif p.get("source") and not allowed and p.get("verdict") in {"correct","wrong","missing"}:
            p["comparison_verdict"]=p["verdict"]
            p["verdict"]="unresolved"
            p["reason"]=reason
        result.append(p)
    return result


def _view(node, accept, author=None):
    from lxml import etree as E
    from .check import resolve_revisions
    holder=E.Element(q("body"));holder.append(copy.deepcopy(node))
    resolve_revisions(holder,accept,author or False)
    return holder[0] if len(holder) else None


def _text(node):
    return "\n".join(paragraph_text(p) for p in node.iter(q("p"))) if node is not None else ""


def restore_deleted_content(root, baseline, plan, author):
    """Undo only isolated tracked deletions bound to the exact baseline.

    Rewrites/moves and possible reclassifications remain untouched. Untracked
    structural loss fails the existing rejection check instead of being guessed.
    """
    if baseline is None:return [],[]
    from .check import signature
    from .financial_occurrences import periods
    rejected=_view(root,False,author)
    base=_view(baseline,True)
    if rejected is None or base is None or signature(rejected)!=signature(base):
        return [],["retention_baseline_binding_failed"]
    policy=plan.get("retention_policy",{})
    requirements=str(policy.get("requirements",[]))
    requirements=re.sub(r"(?:不得|不要|禁止|不能|不允许|不应|不可)(?:随意|擅自|自行)?(?:删除|删去|删掉|移除|精简)","",requirements)
    if re.search(r"删除|删去|删掉|移除|精简|合并段落|delete|remove|omit",requirements,re.I):
        return [],["retention_deletion_scope_requires_resolution"]
    target=set(policy.get("target_periods") or [])
    if not target:
        target={p.get("period") for p in plan.get("positions",[]) if p.get("period")}
    accepted=_view(root,True)
    texts=Counter(paragraph_text(p).strip() for p in accepted.iter(q("p")))
    changes=[];unchecked=[]
    body=root.find(q("body"))
    if body is None:return [],["retention_body_missing"]
    # Rows first, so individual cell restoration cannot hide row deletion markers.
    nodes=list(body.iter(q("tr")))+list(body.iter(q("p")))
    for node in nodes:
        if node.getparent() is None or root not in node.iterancestors():continue
        marker_path=q("trPr") if node.tag==q("tr") else q("pPr")+"/"+q("rPr")
        structural=node.find(marker_path+"/"+q("del"))
        visible=_view(node,True)
        if visible is not None and _text(visible).strip():continue
        own=[n for n in node.iter() if n.tag==q("del") and n.get(q("author"))==author]
        if not own:continue
        revisions=[n for n in node.iter() if n.tag in {q("ins"),q("del"),q("moveFrom"),q("moveTo")}]
        if any(n.tag!=q("del") or n.get(q("author"))!=author for n in revisions):
            unchecked.append("retention_replacement_or_foreign_revision");continue
        old=_view(node,False,author);text=_text(old).strip()
        if not text:continue
        dates={p["end"] for p in periods(text)}
        if dates-target:
            unchecked.append("retention_outside_target_period");continue
        table=next((a for a in node.iterancestors() if a.tag==q("tbl")),None)
        if table is not None:
            if any(r.find(q("trPr")+"/"+q("ins")) is not None for r in table.findall(q("tr"))):
                unchecked.append("retention_possible_row_reclassification");continue
            original_table=_view(table,False,author)
            table_dates={p["end"] for p in periods(_text(original_table))}
            if table_dates-target:
                unchecked.append("retention_table_period_changed");continue
        else:
            if texts.get(text):continue  # Exact content was moved/retained elsewhere.
            siblings=list(node.getparent());at=siblings.index(node)
            if any(n.find('.//'+q("ins")) is not None for n in siblings[max(0,at-1):at+2] if n is not node):
                unchecked.append("retention_possible_paragraph_replacement");continue
        path=root.getroottree().getpath(node)
        node.getparent().replace(node,old)
        changes.append({"kind":"baseline_restore","location":path,"before":"","after":text,
                        "reason":"required_original_content_deleted","financial_status":"unverified"})
        texts[text]+=1
    return changes,sorted(set(unchecked))


def repair_with_evidence(root, plan, author, baseline, implementation):
    from . import financial_occurrences as f
    restored,retention_unchecked=restore_deleted_content(root,baseline,plan,author)
    before=f.audit(plan,f.layout_document(root.find(q("body"))))
    permissions={p["id"]:correction_evidence(plan,p) for p in plan.get("positions",[])}
    safe=copy.deepcopy(plan)
    for p in safe.get("positions",[]):
        if not permissions[p["id"]][0]:
            p.update(expected=None,action="unresolved")
    from .financial_consistency import inspect_output,regressions,coupled
    independent_before=inspect_output(root,plan)
    original_targets={p["id"]:p for p in before["positions"]}
    rolled_back=[];vetoed=set();rollback_events=[]
    for attempt in range(3):
        candidate=copy.deepcopy(root)
        raw=implementation(candidate,safe,author)
        from .check import signature
        if signature(_view(candidate,True))==signature(_view(root,True)):
            candidate=copy.deepcopy(root);raw={"corrected":[]}
        independent_after=inspect_output(candidate,plan)
        worse=regressions(independent_before,independent_after)
        if not worse:break
        related=[p for p in safe.get("positions",[]) if p.get("expected") is not None and any(coupled(original_targets.get(p["id"],p),i) for i in worse)]
        blocked={p["id"] for p in related}
        rollback_events.append({"attempt":attempt+1,"issues":worse,"blocked_positions":sorted(blocked),
                                "candidate_corrections":raw.get("corrected",[])})
        vetoed.update(blocked)
        if not related or attempt==2:
            rolled_back.extend(raw.get("corrected",[]))
            vetoed.update(raw.get("corrected",[]))
            candidate=copy.deepcopy(root);raw={"corrected":[]}
            independent_after=independent_before
            break
        rolled_back.extend(identity for identity in raw.get("corrected",[]) if identity in blocked)
        for p in related:
            p.update(expected=None,action="unresolved")
    root.clear();root.attrib.update(candidate.attrib)
    for child in list(candidate):root.append(child)
    final=f.audit(plan,f.layout_document(root.find(q("body"))))
    final["corrected"]=raw.get("corrected",[])
    final["rolled_back"]=sorted(set(rolled_back))
    final["rollback_events"]=rollback_events
    for p in final["positions"]:
        if p["id"] in vetoed:
            p["writeback_eligible"]=False;p["writeback_reason"]="independent_consistency_regression"
    final["independent_before"]=independent_before
    final["consistency"]=independent_after
    final["restored"]=restored
    final["retention_unchecked"]=retention_unchecked
    final["unresolved_sources"]=list(dict.fromkeys(final.get("unresolved_sources",[])+retention_unchecked))
    previous={p["id"]:p for p in before["positions"]}
    final["changes"]=[{"position_id":p["id"],"kind":"source_correction",
        "before":(previous.get(p["id"],{}).get("target") or {}).get("text"),
        "after":(p.get("target") or {}).get("text"),"source":p.get("source"),
        "reason":permissions.get(p["id"],(False,""))[1]} for p in final["positions"] if p["id"] in final["corrected"]]
    final["decisions"]=[{"position_id":p["id"],"allowed":v[0] and p["id"] not in vetoed,
                           "reason":"independent_consistency_regression" if p["id"] in vetoed else v[1]} for p in plan.get("positions",[]) for v in [permissions[p["id"]]]]
    return final
