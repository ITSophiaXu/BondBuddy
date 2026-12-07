"""Calibrate UNIT_DELETION against clean standards before enabling host restoration.

Each --case names a JSON file with baseline, standard, and optional source_reporting_periods
and target (as in input.json). Relative paths and known_errors.yaml are relative to that case.
The report contains manuscript text and belongs in a private local directory.
"""
import argparse
from collections import Counter
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import re
import sys

from lxml import etree

from eval_direct import axis_pairs, blocks, paired_blocks
from bondbuddy_file_authoring import direct_units, period_terms
from bondbuddy_file_authoring.check import package, resolve_revisions
from bondbuddy_file_authoring.direct_prepare import parse_profile
from bondbuddy_file_authoring.direct_unit_guard import EXPIRY, changed_period, expiry_detail, rewrite_detail
from bondbuddy_file_authoring.finance_ledger import explicit_end
from bondbuddy_file_authoring.word_patch import q, xml


REVERTING = {"UNIT_DELETION"}
# Frozen phase-one update registry. Only this aggregate fingerprint is public.
# It covers case IDs, original/standard byte hashes, reporting periods and approved exceptions.
REGISTERED_CASE_COUNT = 6
REGISTERED_COHORT_SHA256 = "ec91f29ce4c2768edc502cf425a55b3c1facd5aeae2c508c87fcccf772be353e"


def known_errors(path):
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Project rule packs are JSON-compatible YAML; accept native YAML
        # annotations when the optional YAML reader is installed.
        try:
            import yaml
        except ImportError as exc:
            raise ValueError(f"{path}: use JSON-compatible YAML or install PyYAML") from exc
        data = yaml.safe_load(raw)
    rows = data.get("errors", []) if isinstance(data, dict) else data
    result = {}
    for entry in rows:
        loc = entry.get("unit") or entry.get("loc")
        if not isinstance(loc, str) or not re.fullmatch(r"docx/[pt]/[0-9]+(?:/(?:r?[0-9]+|[0-9]+/[0-9]+))?(?:#[a-zA-Z0-9_-]+)?", loc):
            raise ValueError(f"Invalid known-error location in {path}")
        if entry.get("check", "UNIT_DELETION") not in REVERTING:
            continue
        if not str(entry.get("reason", "")).strip():
            raise ValueError(f"Missing known-error reason at {loc}")
        result[loc, entry.get("slot_idx")] = entry["reason"]
    return result


def cohort_identity(reports):
    members = [[r.get(key) for key in ("case", "baseline_sha256", "standard_sha256", "periods", "registered_exceptions")]
               for r in reports]
    names = [entry[0] for entry in members]
    if not all(isinstance(name, str) and name for name in names) or len(set(names)) != len(names):
        return None
    data = json.dumps(sorted(members, key=lambda member: member[0]), ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode("utf-8")).hexdigest()


def decision(reports):
    if len(reports) != REGISTERED_CASE_COUNT or cohort_identity(reports) != REGISTERED_COHORT_SHA256:
        return "list_only"
    return "revert" if all(r.get("complete") is True and r.get("hits") == [] for r in reports) else "list_only"


def evaluate_cases(paths):
    reports = [calibrate(path) for path in paths]
    identity = cohort_identity(reports)
    return {"check": "UNIT_DELETION", "mode": decision(reports), "cases": reports,
            "golden_set": {"expected_cases": REGISTERED_CASE_COUNT, "supplied_cases": len(reports),
                           "observed_sha256": identity, "registered_sha256": REGISTERED_COHORT_SHA256,
                           "matched": len(reports) == REGISTERED_CASE_COUNT and identity == REGISTERED_COHORT_SHA256}}


def write_checks(path, case_paths):
    # Existing callers can always disable restoration. Enabling it requires freshly read files.
    if case_paths == "list_only":
        result = {"mode": "list_only"}
    elif isinstance(case_paths, (list, tuple)) and all(isinstance(p, (str, Path)) for p in case_paths):
        result = evaluate_cases([Path(p) for p in case_paths])
    else:
        raise ValueError("To enable restoration supply all registered case files")
    checks = json.loads(path.read_text(encoding="utf-8"))
    if checks.get("UNIT_DELETION") != result["mode"]:
        checks["UNIT_DELETION"] = result["mode"]
        with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(json.dumps(checks, ensure_ascii=False, indent=2) + "\n")
        try:
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return result


def _paragraph_diff(before, after):
    """Project clean text into original/added spans for the delivery guard's rewrite test."""
    p = etree.Element(q("p"))
    for tag, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        for op, text in ([(None, before[a:b])] if tag == "equal" else
                         [("del", before[a:b]), ("ins", after[c:d])]):
            if not text:
                continue
            parent = p
            if op:
                parent = etree.SubElement(p, q(op), {q("author"): "standard"})
            run = etree.SubElement(parent, q("r"))
            etree.SubElement(run, q("delText" if op == "del" else "t")).text = text
    return p


def _gate_case(spec):
    base_path, ref_path = spec["baseline"], spec["standard"]
    old, new = blocks(base_path), blocks(ref_path)
    pairs = paired_blocks(old, new)
    matched = [(i, j) for i, j in sorted(pairs.items()) if j is not None]
    next_j = {i: k for (i,_),(_,k) in zip(matched, [*matched[1:], (len(old), len(new))])}
    terms = spec.get("terms")
    parts = package(base_path)
    body = xml(parts["word/document.xml"]).find(q("body"))
    resolve_revisions(body, True)
    tables = {t["loc"]: t for t in parse_profile(parts, terms, body=body)[2]}
    ignored = spec["known"]
    hits, exemptions, whole_blocks, unaligned_content = [], [], [], []
    exclusions = Counter()
    seen_sentences = set()
    for block in new:
        if block["kind"] == "p":
            t = block["text"]
            seen_sentences.update(t[a:b].strip() for a,b in direct_units.split_sentences(t))
    def record(u, b, a, basis=None, column_changed=False):
        if basis or column_changed:
            exclusions[basis or "period_changed_column"] += 1
            return
        detail = dict(unit=u["unit"], kind=u["kind"], value=u.get("value"), slot_idx=u.get("slot_idx"),
                      before=b[:220], after=a[:220], original=u["text"][:180])
        if (reason := ignored.get((u["unit"], u.get("slot_idx")))) is not None:
            exemptions.append({**detail, "reason":reason})
            return
        # A sentence still present verbatim somewhere in the accepted standard
        # can expose an alignment error. Other differences are recorded with their
        # matched source context so they can be independently adjudicated.
        detail["classification"] = ("alignment_candidate" if u["kind"] == "sentence" and u["text"].strip() in seen_sentences
                                     else "standard_deletion_without_automatic_basis")
        hits.append(detail)
    for i, b in enumerate(old):
        j = pairs[i]
        loc = b["loc"]
        if j is None:
            whole_blocks.append(loc)
            text = b["text"] if b["kind"] == "p" else "".join(value for row in b["rows"] for value in row)
            if text.strip():
                unaligned_content.append(loc)
            continue
        target = new[j]
        if b["kind"] == "p":
            extras = []
            for extra in new[j+1:next_j[i]]:
                if extra["kind"] != "p":
                    break
                extras.append(extra["text"])
            accepted = "\n".join([target["text"], *extras])
            active = direct_units.deleted_units(b["text"], accepted, loc=loc,ctx=direct_units.UnitContext(terms))
            live = None
            for u in active:
                basis = None
                evidence = u["value"] if u["kind"] == "audit_qualification" else u["text"]
                if terms and period_terms.period_window_ok(evidence, terms):
                    basis = "period_window"
                elif u["kind"] == "sentence" and not direct_units.missing_audit_qualifications(u["text"], accepted):
                    if live is None:
                        live = _paragraph_diff(b["text"], target["text"])
                    following = [_paragraph_diff("",extra) for extra in extras[:1]]
                    if rewrite_detail(u, live, following, "standard", terms):
                        basis = "rewrite"
                record(u,b["text"],accepted,basis)
            continue
        orig, updated = b["rows"], target["rows"]
        if orig == updated:
            continue
        table = tables[loc]
        row_map = axis_pairs([r[0] if r else "" for r in orig], [r[0] if r else "" for r in updated])
        headers = table["rows"][:max(1,table["header_rows"])]
        columns, expiry_cols = {}, set()
        for ri, h in enumerate(headers):
            nr = row_map.get(ri)
            target_head = updated[nr] if nr is not None else []
            col_map = dict(enumerate(range(len(h)))) if len(h) == len(target_head) else axis_pairs([c["text"] for c in h],target_head)
            for ci, cell in enumerate(h):
                cj = col_map[ci]
                old_header = cell["text"]
                new_header = target_head[cj] if cj is not None else ""
                for gc in range(cell["gc"],cell["gc"]+cell["span"]):
                    if EXPIRY.search(old_header):
                        expiry_cols.add(gc)
                    if explicit_end(old_header) or explicit_end(new_header):
                        columns[gc] = old_header,new_header
        for ri, row in enumerate(orig):
            target_idx = row_map[ri]
            row_meta = table["rows"][ri]
            if target_idx is None:
                if not any(s.strip() for s in row) or all(cell.get("vmerge") == "continue" for cell in row_meta):
                    continue
                text = " | ".join(row)
                unit = dict(unit=f"{loc}/r{ri}",kind="row",text=text)
                basis = "expired" if expiry_detail(row_meta,expiry_cols,terms) else None
                record(unit,text,"",basis,any(changed_period(o,n,terms) for o,n in columns.values()))
                continue
            new_row = updated[target_idx]
            col_map = dict(enumerate(range(len(row)))) if len(row) == len(new_row) else axis_pairs(orig[0],updated[0])
            for ci, val in enumerate(row):
                cj = col_map.get(ci)
                after = new_row[cj] if cj is not None and cj < len(new_row) else ""
                if after == val:
                    continue
                ctx = direct_units.UnitContext(terms=terms,row_label=row[0],table_title=table["caption"])
                old_header,new_header = columns.get(row_meta[ci]["gc"],("","")) if ri>=len(headers) else ("","")
                for u in direct_units.deleted_units(val,after,loc=f"{loc}/{ri}/{ci}",kind="cell",ctx=ctx):
                    evidence = (old_header if u["kind"] in {"cell","cell_number"} else
                                u["value"] if u["kind"] == "audit_qualification" else u["text"])
                    basis = "period_window" if terms and period_terms.period_window_ok(evidence,terms) else None
                    if (not basis and u["kind"] == "sentence" and not direct_units.missing_audit_qualifications(u["text"],after)
                            and rewrite_detail(u, _paragraph_diff(val,after), (), "standard", terms)):
                        basis = "rewrite"
                    record(u,val,after,basis,changed_period(old_header,new_header,terms))
    return dict(case=spec["case"], complete=bool(old and new and matched) and not unaligned_content, baseline_sha256=sha256(base_path.read_bytes()).hexdigest(),
                standard_sha256=sha256(ref_path.read_bytes()).hexdigest(), baseline_blocks=len(old),standard_blocks=len(new),
                aligned_blocks=len(matched), unmatched_whole_blocks=whole_blocks, unaligned_content=unaligned_content, hits=hits,
                excluded=dict(exclusions), known_errors=exemptions)


def calibrate(case_path):
    cfg = json.loads(case_path.read_bytes())
    terms = period_terms.terms(cfg) if cfg.get("source_reporting_periods") else None
    baseline = case_path.parent / cfg["baseline"]
    standard = case_path.parent / cfg["standard"]
    before = (sha256(baseline.read_bytes()).hexdigest(), sha256(standard.read_bytes()).hexdigest())
    known = known_errors(case_path.parent / "known_errors.yaml")
    report = _gate_case(dict(case=cfg.get("case", case_path.parent.name), terms=terms,
                             baseline=baseline, standard=standard, known=known))
    if before != (report["baseline_sha256"], report["standard_sha256"]):
        raise ValueError("Calibration inputs changed during comparison")
    report["periods"] = [[d.isoformat() for d in dates] for dates in ((terms.src, terms.tgt) if terms else ((), ()))]
    report["registered_exceptions"] = sorted(([unit, slot, why] for (unit, slot), why in known.items()),
                                             key=lambda entry: (entry[0], str(entry[1])))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",type=Path, action="append", required=True,help="case JSON (repeat for every standard)")
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--checks",type=Path,help="update this checks.yaml with the combined decision")
    args = parser.parse_args()
    result = write_checks(args.checks, args.case) if args.checks else evaluate_cases(args.case)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(result['cases'])} standards; {sum(len(r['hits']) for r in result['cases'])} hits; "
          f"UNIT_DELETION={result['mode']}")


if __name__ == "__main__":
    main()
