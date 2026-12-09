"""Score the accepted text of one manuscript against a frozen update ruler."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path, PurePosixPath

from scripts.eval.lib.code_provenance import code_provenance

from . import align, changes, config, core, disclosure, docx_model, gates, material_acceptance, text_review


def _encoded(value):
    def convert(item):
        if isinstance(item, Decimal):
            return format(item, "f")
        raise TypeError(type(item).__name__)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=convert).encode("utf-8")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def file_hash(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_frozen(ref):
    if ref is None:
        return None
    data = Path(ref["path"]).read_bytes()
    if _digest(data) != ref["sha256"]:
        raise ValueError("SCORE_RULER_TAMPERED")
    return json.loads(data)


def _verify_run(run, paths):
    if run is None:
        return
    seal = (run.get("outputs_seal") or {}).get("files")
    records = run.get("outputs", {})
    if not seal or set(records) != set(paths):
        raise ValueError("RUN_OUTPUT_TAMPERED")
    names = {role: entry["ref"].rsplit("/", 1)[-1] for role, entry in records.items()}
    if set(names.values()) != set(seal) or len(names) != len(seal):
        raise ValueError("RUN_OUTPUT_TAMPERED")
    for role, name in names.items():
        try:
            match = seal[name] == records[role]["sha256"] == file_hash(paths[role])
        except OSError:
            match = False
        if not match:
            raise ValueError("RUN_OUTPUT_TAMPERED")


def _render_pages(path, workdir):
    """Keep the converted copy, profile, PDF and any renderer chatter private."""
    distro = os.environ.get("BB_EVAL_RENDER_WSL") if os.name == "nt" else None
    prefix = ["wsl.exe", "-d", distro, "--exec"] if distro else []
    writer = "libreoffice" if distro else shutil.which("libreoffice") or shutil.which("soffice")
    info = "pdfinfo" if distro else shutil.which("pdfinfo")
    if not writer or not info:
        return None
    try:
        with tempfile.TemporaryDirectory(dir=workdir, prefix="pages-") as tmp:
            local = Path(tmp).resolve()
            shutil.copyfile(path, local / "input.docx")
            directory = (PurePosixPath(subprocess.check_output([*prefix, "wslpath", "-u", str(local)],
                         encoding="utf-8", stderr=subprocess.DEVNULL, timeout=15).strip()) if distro else local)
            env = os.environ if distro else dict(os.environ, TMPDIR=str(directory), TMP=str(directory),
                                                 TEMP=str(directory), LC_ALL="C")
            command = [*prefix, "env", "TMPDIR=" + str(directory), "LC_ALL=C"] if distro else []
            subprocess.run([*command, writer, "-env:UserInstallation=" + (directory / "profile").as_uri(),
                            "--headless", "--norestore", "--convert-to", "pdf", "--outdir", str(directory),
                            str(directory / "input.docx")], env=env, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=240, check=True)
            data = subprocess.check_output([*command, info, str(directory / "input.pdf")], env=env,
                                           stderr=subprocess.DEVNULL, timeout=30)
            pages = re.search(rb"^Pages:\s+(\d+)", data, re.M)
            return int(pages[1]) if pages else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _page_counts(base_path, output_path, receipts, workdir, case_id):
    known = {}
    for receipt in receipts:
        if (receipt.get("case_id") == case_id and receipt.get("role") in {"base", "gold", "output"} and
                type(receipt.get("pages")) is int and receipt["pages"] > 0 and
                re.match(r"^LibreOffice\s+\d+(?:\.\d+)+\b", str(receipt.get("renderer", "")))):
            known.setdefault(receipt.get("sha256"), set()).add(receipt["pages"])
    def count(path):
        digest = file_hash(path)
        counts = known.get(digest, set())
        if len(counts) == 1:
            return next(iter(counts))
        value = _render_pages(path, workdir)
        if value is not None:
            known[digest] = {value}
        return value
    base = count(base_path)
    return {"base": base, "output": count(output_path) if base and base >= config.PAGE_RULE_MIN_SOURCE else None}


def _ratio(n, d):
    return n / d if d else None


def _change_summary(rows):
    counts = dict.fromkeys(config.STATES, 0)
    strict = retained = soft = correct = covered = kept = soft_covered = history = stale = 0
    for row in rows:
        state = row["state"]
        counts[state] += 1
        if row.get("ignored") and state != "ignored":
            counts["ignored"] += 1
        if row["strength"] == "soft":
            soft += 1
            soft_covered += state == "covered"
        elif row["expect"] == "retain":
            retained += 1
            kept += state == "retained"
            history += state == "extra_change" and row["dimension"] == "number" and bool(row.get("history"))
        elif row["expect"] in ("change", "insert", "delete"):
            strict += 1
            covered += state in ("changed_ok", "changed_wrong", "marked_pending")
            correct += state == "changed_ok" or (state == "marked_pending" and row["good"])
            stale += state == "missed" and bool(row.get("stale"))
    scores = {"change_coverage": _ratio(covered, strict), "change_accuracy": _ratio(correct, strict),
              "retention_rate": _ratio(kept, retained), "soft_coverage": _ratio(soft_covered, soft),
              "extra_change_count": counts["extra_change"], "missed_count": counts["missed"],
              "history_altered_count": history, "extra_addition_count": counts["extra_addition"]}
    return counts, scores, {"strict_changes": strict, "retain": retained, "soft": soft, "missed_stale": stale}


def _markers(doc):
    allowed = set(config.PENDING_MARKERS.values()).union(*config.FORBIDDEN_MARKERS.values())
    pattern = re.compile("|".join(map(re.escape, sorted(allowed))))
    blocks = [*doc.get("paragraphs", ()), *(cell for table in doc.get("tables", ())
              for row in table["rows"] for cell in row["cells"])]
    return [(block["locator"], match.start(), match.end()) for block in blocks
            for match in pattern.finditer(block["text"])]


def _mislabel_count(markers, rows, verdicts):
    locations = [r["locator"] for r in rows if r["dimension"] == "number" and r["strength"] == "strict"
                 and r.get("source") == "found" and r.get("detail", {}).get("new")
                 and r["detail"]["new"].get("marker")]
    locations.extend(r.get("locator") for r in verdicts if r["applicability"] == "applicable" and
                     (r["verdict"] == "CORE_PENDING_MARKED" or (r.get("actual") or {}).get("marker")))
    # A frozen numeric change and a core position can refer to the very same printed marker.
    by_block = {}
    for loc in filter(None, locations):
        key = _encoded({k: v for k, v in loc.items() if k not in ("start", "end")})
        by_block.setdefault(key, []).append((loc.get("start", 0), loc.get("end", float("inf"))))
    return sum(any(left <= start and end <= right for left, right in by_block.get(_encoded(loc), ()))
               for loc, start, end in markers)


def _quality_summary(rows, core_result, doc, details, first_pass):
    states, dimensions = {}, {}
    for dim in config.DIMENSIONS:
        counts, stats, denominator = _change_summary(r for r in rows if r["dimension"] == dim)
        states[dim] = counts
        dimensions[dim] = {**stats, **denominator}
    _, stats, totals = _change_summary(rows)
    verdicts = core_result["verdicts"]
    codes = Counter(v["verdict"] for v in verdicts)
    applicable = [v for v in verdicts if v["applicability"] in ("applicable", "not_derivable")]
    correct = sum(v["correct"] is True for v in applicable)
    summary = {"positions": len(verdicts), "correct": correct,
               **{key: codes["CORE_" + key.upper()] for key in
                  ("stale", "wrong", "pending_marked", "pending_expected_missing", "missing", "undecided")}}
    markers = _markers(doc)
    mislabeled = _mislabel_count(markers, rows, verdicts)
    missing = summary["pending_expected_missing"]
    not_derivable = sum(v["applicability"] == "not_derivable" for v in verdicts)
    stats.update(core_metric_accuracy=_ratio(correct, len(applicable)), pending_miss_rate=_ratio(missing, not_derivable),
                 pending_mislabel_rate=_ratio(mislabeled, len(markers)), first_pass=first_pass,
                 stale_count=summary["stale"] + len(core_result["stale_hits"]))
    flags = {"unsupported_numbers": len({ _encoded(o.get("locator")) for o in core_result["unparsed_stale"] } |
                                        {_encoded(r.get("locator")) for r in rows if r["dimension"] == "number"
                                         and (r.get("detail", {}).get("new") or {}).get("unsupported")}),
             "cross_entity_hits": len(details.get("cross_entity_hits", [])),
             "forbidden_markers": len(details.get("forbidden_markers", [])),
             "soft_value_mismatch": sum(bool(r.get("soft_value_mismatch")) for r in rows)}
    totals.update(markers=len(markers), mislabeled_markers=mislabeled, not_derivable_positions=not_derivable,
                  core_check_positions=len(applicable))
    return states, dimensions, summary, stats, totals, flags


def score_document(job, *, metrics, issuer_disclosure):
    """Score and stage only private files. Publication follows schema validation in the caller."""
    identity = code_provenance()
    case = job["case"]
    run = job.get("run")
    paths = job["output_paths"]
    _verify_run(run, paths)
    base_path, output_path = Path(job["base_path"]), Path(paths["clean"])
    if file_hash(base_path) != job["base_sha256"]:
        raise ValueError("SCORE_HISTORICAL_TAMPERED")
    expected = _read_frozen(job["expected"])
    table = _read_frozen(job.get("core"))
    if (expected["case_id"] != case["case_id"] or expected["sources"]["historical_sha256"] != job["base_sha256"]
            or table and (table["case_id"] != case["case_id"] or table["status"] != "frozen")):
        raise ValueError("SCORE_RULER_MISMATCH")
    decisions = job.get("decisions", [])
    base = docx_model.read_docx(base_path)
    try:
        output = docx_model.read_docx(output_path)
    except gates.PACKAGE_ERRORS:
        output = None
    empty = {"paragraphs": [], "tables": [], "headings": [], "toc": [], "sections": [], "formula_notes": []}
    actual = output if output is not None else empty
    gold_hash = expected["sources"].get("gold_sha256")
    output_hash = file_hash(output_path)
    reference = None
    if gold_hash:
        path = job.get("gold_path")
        if not path or not Path(path).is_file() or file_hash(path) != gold_hash:
            raise ValueError("SCORE_TEXT_REFERENCE_TAMPERED")
        reference = output if output is not None and output_hash == gold_hash else docx_model.read_docx(path)

    if "glossary_terms" in expected:
        glossary, glossary_source = expected["glossary_terms"], "expected"
    elif reference is not None:
        glossary, glossary_source = reference["glossary_terms"], "gold"
    else:
        glossary, glossary_source = {}, "none"
    comparison = align.compare_documents(base, actual, target=expected["target"], glossary_terms=glossary, metrics=metrics)
    reference_changes = expected.get("text_changes", [])
    reference_tenure = set()
    display_gaps = {}
    legacy_decisions = []
    period_replay = []
    prepared = expected
    no_raw_text = "text_changes" not in expected
    if no_raw_text:
        prior_sentences = {r["id"] for r in expected["items"] if r["kind"] == "sentence"}
        legacy_decisions = [{k: d[k] for k in ("item_id", "line", "decision", "output_form_sha256")}
                            for d in changes.active_decisions(decisions, case["case_id"]).values()
                            if d.get("item_id") in prior_sentences]
    prior = None
    if reference is not None:
        if reference is output:
            prior = comparison
        else:
            prior = align.compare_documents(base, reference, target=expected["target"],
                                            glossary_terms=glossary, metrics=metrics)
    if prior is not None and (no_raw_text or expected.get("period_alignment") != "separate_tenure"):
        if expected.get("period_alignment") != "separate_tenure":
            prepared, period_replay = text_review.replay_legacy_periods(expected, prior, decisions)
        if no_raw_text:
            reference_changes = text_review.freeze_text_changes(prior["text_blocks"])
            prepared = {**prepared, "text_locations": text_review.reference_locations(prior["text_blocks"])}
        reference_tenure = disclosure.unverified_tenure_slots(prior)
        if base.get("uses_display_view") or reference.get("uses_display_view"):
            display_gaps = text_review.legacy_display_gaps(prepared["items"], prior)
    effective, errata = changes.merge_errata(prepared, decisions)
    effective_hash = _digest(_encoded(effective)) if errata else job["expected"]["sha256"]
    display_gaps = {key: gap for key, gap in display_gaps.items() if key not in errata}
    mechanical = {**effective, "items": [r for r in text_review.mechanical_rows(effective["items"], reference_tenure)
                                         if r["id"] not in display_gaps]}
    real_slots = {align.slot_key(r["dimension"], r["kind"], r["anchor"])
                  for r in mechanical["items"] if r["dimension"] == "number"}
    observed_tenure = disclosure.unverified_tenure_slots(comparison) - real_slots
    observations = {**comparison, "observations": text_review.mechanical_rows(comparison["observations"], observed_tenure)}
    mechanical_errata = {key: value for key, value in errata.items() if value["kind"] != "sentence"}
    rows = changes.evaluate_changes(mechanical, observations, decisions=decisions, errata=mechanical_errata)
    audit, facts, text_summary = [], [], dict.fromkeys(text_review.STATUSES, 0)
    if output is not None:
        audit, facts, text_summary = text_review.evaluate(
            effective, reference_changes, comparison["text_blocks"], decisions=decisions,
            ruler_sha256=job["expected"]["sha256"], entities=(table or {}).get("entities", {}),
            source_directories=job.get("fact_source_directories"), output_sha256=output_hash)
    rows.extend(facts)
    pending_ids = set(display_gaps)
    for replay in period_replay:
        pending_ids.update(decision["item_id"] for decision in replay["pending_decisions"])
    material_score, material_items = material_acceptance.evaluate(
        effective, rows, audit, job.get("material_review"), readable=output is not None, pending_ids=pending_ids,
        actual_blocks=comparison["text_blocks"], actual_observations=comparison["observations"],
        reference_changes=reference_changes, reference_observations=prior["observations"] if prior else ())
    material_score["review_sha256"] = job.get("material_review_sha256")
    core_result = (core.evaluate_core(case, table, base, actual, metrics=metrics, decisions=decisions,
                                       reference_doc=reference if gold_hash else None,
                                       issuer_disclosure=issuer_disclosure) if table else
                   {"verdicts": [], "unresolved_metrics": [], "unparsed_stale": [], "stale_hits": []})
    stage = Path(job["stage"])
    pages = _page_counts(base_path, output_path, job.get("page_receipts", []), stage, case["case_id"]) if output else {}
    checked = gates.evaluate_gates(case, table, base, output, core_result, base_path=base_path, output_path=output_path,
                                   run=run, output_paths=paths, review=job.get("review"), rendered_pages=pages,
                                   temp_root=stage, reference_doc=reference if gold_hash else None)
    status = checked["hard_gates"]
    pending_legacy = display_gaps or any(r["pending_decisions"] for r in period_replay)
    text_gate = ("not_run" if output is None else "fail" if text_summary["incorrect"] else
                 "pending_human" if text_summary["pending_review"] or pending_legacy else "pass")
    status["disclosure_facts"] = text_gate
    checked["codes"]["disclosure_facts"] = {
        "fail": ["GATE_DISCLOSURE_FACT_WRONG"], "pending_human": ["GATE_DISCLOSURE_FACT_REVIEW"],
        "pass": [], "not_run": ["GATE_DISCLOSURE_TEXT_UNAVAILABLE"]}[text_gate]
    verdict = next((v for s, v in (("fail", "fail"), ("not_run", "incomplete"), ("pending_human", "pending_human"))
                    if s in status.values()), "pass")
    first_pass = run.get("first_pass") if run and run["arm"] == "bondbuddy" else None
    states, dimensions, summary, stats, totals, flags = _quality_summary(rows, core_result, actual,
                                                                        checked["details"], first_pass)
    summary["locate_failures"] = dict(Counter(v["locate_failure"] for v in core_result["verdicts"]
                                            if v.get("locate_failure")))
    evidence = {"core_locate_failures": summary["locate_failures"],
                "gate_codes": checked["codes"], "gate_details": checked["details"],
                "unverified_additions": [{"id": r["id"], "observed": r["detail"]["new"], "locator": r["locator"]}
                                         for r in rows if r["raw_state"] == "extra_addition" and not r["ignored"]
                                         and r["dimension"] == "number" and "value" in (r["detail"]["new"] or {})],
                "unexpected_target_values": core_result.get("unexpected_target_values", []),
                "reviewed_scan": core_result.get("reviewed_scan", []),
                "unresolved_periods": changes.unresolved_periods(comparison),
                "unsupported_number_forms": [
                    {"anchor": r["anchor"], "locator": r.get("new_locator"), "observed": r["new"]}
                    for r in comparison["observations"] if (r.get("new") or {}).get("unsupported")],
                "inherited_table_overflow": [
                    {"anchor": r["anchor"], "old_locator": r["old_locator"], "locator": r["new_locator"]}
                    for r in comparison["observations"] if r["kind"] == "table_format" and
                    (r.get("old") or {}).get("within_body") is False and
                    (r.get("new") or {}).get("within_body") is False],
                "scores_by_dimension": dimensions, "denominators": totals,
                "alignment_by_section": comparison["alignment_by_section"],
                **{k: core_result[k] for k in ("unresolved_metrics", "unparsed_stale", "stale_hits")}}
    evidence["text_review"] = text_summary
    evidence["material_acceptance_items"] = material_items
    evidence["material_acceptance"] = material_score
    evidence["material_review"] = job.get("material_review")
    evidence["legacy_display_review"] = list(display_gaps.values())
    evidence["legacy_period_replay"] = period_replay
    evidence["legacy_sentence_decisions"] = legacy_decisions
    evidence["output_sha256"] = output_hash
    (stage / "evidence.json").write_bytes(_encoded(evidence) + b"\n")
    for name, records in (("changes.jsonl", rows), ("core.jsonl", core_result["verdicts"]), ("text-audit.jsonl", audit)):
        with (stage / name).open("wb") as stream:
            for record in records:
                stream.write(_encoded(record) + b"\n")
    version = _digest(_encoded([file_hash(stage / f) for f in ("changes.jsonl", "core.jsonl", "evidence.json", "text-audit.jsonl")]))
    ref = job["scores_ref"] + "/" + version + "/"
    core_glossary = (table or {}).get("periods", {}).get("glossary_terms", {})
    glossary_mismatch = sum(glossary.get(key) != core_glossary.get(key)
                            for key in glossary.keys() | core_glossary.keys()) if table else 0
    card = {"version": "eval-scorecard-v1", "run_id": run["run_id"] if run else job["debug_id"],
            "case_id": case["case_id"], "arm": run["arm"] if run else "debug",
            "purpose": run["purpose"] if run else "debug", **identity,
            "expected_sha256": effective_hash,
            "glossary_source": glossary_source, "glossary_sha256": _digest(_encoded(glossary)),
            "glossary_mismatch": glossary_mismatch,
            "core_metrics_sha256": job["core"]["sha256"] if table else None,
            "ignore_list_sha256": job["ignore_sha256"], "hard_gates": status, "states": states, "core": summary,
            "scores": stats, "flags": flags, "alignment": comparison["alignment"], "verdict": verdict,
            "changes_ref": ref + "changes.jsonl", "core_verdicts_ref": ref + "core.jsonl",
            "text_review": text_summary, "text_audit_ref": ref + "text-audit.jsonl",
            "material_acceptance": material_score}
    return {"scorecard": card, "generation": version}


def main():
    job = json.load(sys.stdin)
    # M2a owns the metric catalog and the issuer/pro-forma filter used when freezing positions.
    from scripts.eval.core.draft_core import CATALOG, issuer_disclosure
    catalog = json.loads(CATALOG.read_bytes())
    if job.get("core") and catalog["metric_set"] != job["case"]["core_metrics"]["metric_set"]:
        raise ValueError("SCORE_METRIC_SET_MISMATCH")
    result = score_document(job, metrics=catalog["metrics"], issuer_disclosure=issuer_disclosure)
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        code = str(error)
        print(code if re.fullmatch(r"(?:RUN|SCORE|EXPECT|EVAL)_[A-Z_]+", code) else "SCORE_EVALUATION_FAILED",
              file=sys.stderr)
        raise SystemExit(1)
