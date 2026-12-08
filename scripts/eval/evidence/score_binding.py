"""Reproduce the scorer's effective ruler from the immutable ruler and decision bytes."""
import json
from pathlib import Path

from scripts.eval.scorers.update import align, changes, docx_model, score, text_review


def _prepared(expected, job, decisions):
    # Older frozen files acquire their reference locations and tenure alignment
    # before the scorer merges corrections. Both affect the canonical digest.
    lacks_text = "text_changes" not in expected
    legacy_dates = expected.get("period_alignment") != "separate_tenure"
    if not expected["sources"].get("gold_sha256") or not (legacy_dates or lacks_text):
        return expected
    from scripts.eval.core.draft_core import CATALOG

    for role in ("historical", "gold"):
        if score.file_hash(job[role+"_path"]) != expected["sources"][role+"_sha256"]:
            raise ValueError("EVIDENCE_SCORE_LEGACY_SOURCE_MISMATCH")
    old = docx_model.read_docx(job["historical_path"])
    gold = docx_model.read_docx(job["gold_path"])
    metrics = json.loads(CATALOG.read_bytes())["metrics"]
    prior = align.compare_documents(old, gold, target=expected["target"],
                                    glossary_terms=gold["glossary_terms"], metrics=metrics)
    ruler = expected
    if legacy_dates:
        ruler, _ = text_review.replay_legacy_periods(ruler, prior, decisions)
    if lacks_text:
        ruler = {**ruler, "text_locations":text_review.reference_locations(prior["text_blocks"])}
    return ruler


def ruler_binding(job, card, generation):
    data = Path(job["expected_path"]).read_bytes()
    frozen_hash = score._digest(data)
    if frozen_hash != job["expected_sha256"]:
        raise ValueError("EVIDENCE_SCORE_FROZEN_RULER_MISMATCH")
    expected = json.loads(data)
    if expected["case_id"] != job["case_id"]:
        raise ValueError("EVIDENCE_SCORE_FROZEN_CASE_MISMATCH")
    try:
        snapshot = Path(job["decision_path"]).read_bytes()
    except FileNotFoundError:
        snapshot = b""
    decision_hash = score._digest(snapshot)
    if decision_hash != card.get("ignore_list_sha256"):
        raise ValueError("EVIDENCE_SCORE_DECISION_SNAPSHOT_MISMATCH")
    decisions = [json.loads(line) for line in snapshot.splitlines() if line]
    active = changes.active_decisions(decisions, expected["case_id"]).values()
    effective_hash, errata = frozen_hash, {}
    if any(entry["decision"] == "gold_erratum" for entry in active):
        effective, errata = changes.merge_errata(_prepared(expected, job, decisions), decisions)
        if errata:
            effective_hash = score._digest(score._encoded(effective))
    if effective_hash != card["expected_sha256"]:
        raise ValueError("EVIDENCE_SCORE_EFFECTIVE_RULER_MISMATCH")
    return {"frozen_expected_sha256":frozen_hash, "effective_expected_sha256":effective_hash,
            "ignore_list_sha256":decision_hash, "decision_rows":len(decisions),
            "applied_errata":[{"item_id":iid, "line":e["line"], "excluded":e["excluded"]}
                              for iid,e in sorted(errata.items())],
            "generation_sha256":generation}
