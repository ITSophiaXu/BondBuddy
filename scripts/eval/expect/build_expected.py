"""Build one case's private expected changes from the shared document comparison."""

import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


EVAL_DIR = Path(__file__).resolve().parents[1]
ROOT = EVAL_DIR.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXTRACTOR_VERSION = "eval-expect-6-dev"
DIMENSIONS = {"number": "N", "text": "T", "structure": "S", "format": "F"}
NUMERIC = {"table_cell", "narrative_number"}
PRESERVE_STRUCTURE = {"heading", "toc_entry", "table_shape", "formula_note"}
PRESERVE_FORMAT = {"section_format", "paragraph_format", "table_format"}
PRESERVED = PRESERVE_STRUCTURE | PRESERVE_FORMAT
COLUMN_FORMAT = {"new_column_format", "number_display"}
ACTIONS = {"unchanged": "retain", "changed": "change", "added": "insert", "deleted": "delete"}
COUNT_KEYS = ("retain", "change", "insert", "delete", "reword", "strict", "soft")


class ExpectedError(ValueError):
    """Public error code with no case text, source path or value."""


def json_default(value):
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, "f")
    raise TypeError("EXPECT_OBSERVATION_INVALID")


def canonical(value):
    return json.dumps(value, default=json_default, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def item_id(dimension, kind, expect, anchor, occurrences):
    key = canonical(dict(dimension=dimension, kind=kind, expect=expect, anchor=anchor))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    base = f"{DIMENSIONS[dimension]}-{digest}"
    occurrences[base] += 1
    return base if occurrences[base] == 1 else f"{base}-{occurrences[base]}"


def expected_action(kind, actual, has_gold):
    if actual not in ACTIONS:
        raise ExpectedError("EXPECT_OBSERVATION_INVALID")
    if kind in PRESERVED:
        if actual == "added" or (kind == "paragraph_format" and actual == "deleted"):
            return None
        return "retain", "strict"
    if kind == "number_display" and actual in {"unchanged", "changed"}:
        return "retain", "strict"
    if not has_gold:
        return None
    action = ACTIONS[actual]
    if kind in NUMERIC:
        if actual == "deleted" and kind == "table_cell":
            return None
        return action, "soft" if actual == "deleted" else "strict"
    if kind == "period_expr":
        return None if actual == "deleted" else (action, "strict")
    if kind == "sentence":
        if actual == "changed":
            return "reword", "soft"
        return action, "strict" if actual == "unchanged" else "soft"
    if kind in {"period_column", "table_row"}:
        if actual in {"added", "deleted"}:
            return action, "strict" if kind == "period_column" else "soft"
        return None
    if kind in COLUMN_FORMAT:
        return ("insert", "strict") if actual == "added" else None
    raise ExpectedError("EXPECT_OBSERVATION_INVALID")


def historical_number(observation, cutoff):
    anchor = observation["anchor"]
    new = observation.get("new") or {}
    old = observation.get("old") or {}
    if observation["kind"] == "period_expr":
        period = new.get("period") or old.get("period")
    else:
        period = (anchor.get("period") or (anchor.get("column") or {}).get("period") or
                  new.get("period") or old.get("period"))
    return bool(period and period.get("end") and period["end"] < cutoff)


def present(value):
    """A missing optional property has no JSON-schema value."""
    if not isinstance(value, dict) or not value:
        raise ExpectedError("EXPECT_OBSERVATION_INVALID")
    optional = {"value", "unit", "period", "decimal_places", "metric_label", "quote_hint"}
    return {key: part for key, part in value.items() if part is not None or key not in optional}


def found_in_sources(value, sources):
    if value.get("value") is None or value.get("unit") is None:
        return False
    decimal = Decimal(str(value["value"]))
    places = value.get("decimal_places", max(0, -decimal.as_tuple().exponent))
    return sources.contains(decimal, value["unit"], places)


def deviation(observation, reason, identifier=None):
    return {
        "id": identifier, "reason": reason, "dimension": observation["dimension"],
        "kind": observation["kind"], "anchor": observation["anchor"], "actual": observation["actual"],
        "old": observation.get("old"), "gold": observation.get("new"),
        "reference": observation.get("reference"), "old_locator": observation.get("old_locator"),
        "gold_locator": observation.get("new_locator"),
    }


def reference_gap(kind, value):
    if kind == "period_expr" and "unresolved_period" in value:
        return "reference_period_unresolved"
    if kind in NUMERIC:
        if value.get("blank"):
            return "reference_amount_blank"
        if "unsupported" in value:
            return "reference_amount_unsupported"
    return None


def project_observations(observations, *, cutoff, has_gold, source_index, format_equal):
    items, deviations = [], []
    occurrences = Counter()
    for obs in observations:
        dimension, kind, actual = obs["dimension"], obs["kind"], obs["actual"]
        rule = expected_action(kind, actual, has_gold)
        if rule is None:
            continue
        expect, strength = rule
        anchor = present(obs["anchor"])
        adjacent_format = kind in COLUMN_FORMAT and expect == "insert"
        if adjacent_format and not obs.get("reference"):
            deviations.append(deviation(obs, "adjacent_historical_column_unavailable"))
            continue
        identifier = item_id(dimension, kind, expect, anchor, occurrences)
        item = dict(id=identifier, dimension=dimension, kind=kind, expect=expect,
                    strength=strength, anchor=anchor)
        if expect != "insert":
            item["old"] = present(obs.get("old"))
        if expect not in {"retain", "delete"}:
            source = obs.get("reference") if adjacent_format else obs.get("new")
            item["new"] = present(source)
            gap = reference_gap(kind, item["new"])
            if gap:
                deviations.append(deviation(obs, gap, identifier))
        if dimension == "number":
            item["history"] = historical_number(obs, cutoff)
        if kind in NUMERIC and expect in {"change", "insert"}:
            found = found_in_sources(item["new"], source_index)
            item["source"] = "found" if found else "unknown"
            item["strength"] = "strict" if found else "soft"
        if expect == "retain" and (kind in PRESERVED or kind == "number_display") and actual != "unchanged":
            deviations.append(deviation(obs, "gold_differs_from_required_retention", identifier))
        if adjacent_format and not format_equal(kind, item["new"], present(obs.get("new"))):
            deviations.append(deviation(obs, "gold_differs_from_adjacent_historical_column", identifier))
        items.append(item)
    return items, deviations


def validate_override(accept_low, reason):
    if (reason is not None and not accept_low) or (accept_low and not (reason and reason.strip())):
        raise ExpectedError("EXPECT_ALIGNMENT_REASON_REQUIRED")


def make_expected(case_id, sources, target, comparison, *, source_index, format_equal,
                  freeze=False, accept_low=False, reason=None, extractor_version=EXTRACTOR_VERSION, glossary_terms=None):
    validate_override(accept_low, reason)
    raw = comparison["alignment"]
    total, aligned = raw["historical_paragraphs"], raw["aligned"]
    if not (isinstance(total, int) and isinstance(aligned, int) and 0 <= aligned <= total):
        raise ExpectedError("EXPECT_ALIGNMENT_INVALID")
    rate = aligned / total if total else 0.0
    low = rate < 0.90
    if freeze and low and not accept_low:
        raise ExpectedError("EXPECT_ALIGNMENT_LOW")
    alignment = dict(historical_paragraphs=total, aligned=aligned, rate=rate,
                     accepted_low_reason=reason.strip() if low and accept_low else None)
    observations = comparison["observations"]
    # Older saved/intermediate comparisons have only masked sentence observations.
    # Current document comparisons keep the raw text separately from scoreable requirements.
    if "text_blocks" in comparison:
        from scripts.eval.scorers.update import disclosure, text_review
        observations = text_review.mechanical_rows(observations, disclosure.unverified_tenure_slots(comparison))
    items, deviations = project_observations(
        observations, cutoff=target["stock"], has_gold=sources["gold_sha256"] is not None,
        source_index=source_index, format_equal=format_equal)
    counts = dict.fromkeys(COUNT_KEYS, 0)
    for item in items:
        counts[item["expect"]] += 1
        counts[item["strength"]] += 1
    if extractor_version == EXTRACTOR_VERSION:
        # Saved comparisons without raw text or the original glossary retain their earlier format.
        if "text_blocks" not in comparison:
            extractor_version = "eval-expect-4"
        elif glossary_terms is None:
            extractor_version = "eval-expect-5"
    expected = dict(version="expected-changes-v1", case_id=case_id, extractor_version=extractor_version,
                    sources=sources, target=target, alignment=alignment, counts=counts, items=items)
    if extractor_version == EXTRACTOR_VERSION:
        expected["glossary_terms"] = glossary_terms
    if "text_blocks" in comparison:
        expected["text_changes"] = text_review.freeze_text_changes(comparison["text_blocks"])
        expected["text_locations"] = text_review.reference_locations(comparison["text_blocks"])
        if comparison.get("period_alignment") == "separate_tenure":
            expected["period_alignment"] = comparison["period_alignment"]
    return expected, deviations


def call_store(mode, case_id, *, case_directory=None, home=None, payload=None):
    command = ["node", str(EVAL_DIR / "expect" / "store_expected.mjs"), "--mode", mode, "--case", case_id]
    if case_directory:
        command.extend(["--case-dir", str(case_directory)])
    if home:
        command.extend(["--home", str(home)])
    env = {**os.environ, "BB_EVAL_PYTHON": sys.executable}
    run = subprocess.run(command, input=canonical(payload) if payload is not None else None,
                         capture_output=True, encoding="utf-8", env=env)
    if run.returncode:
        code = run.stderr.strip()
        raise ExpectedError(code if re.fullmatch(r"[A-Z][A-Z_]+", code) else "EXPECT_STORE_FAILED")
    return json.loads(run.stdout)


def build_case(case_id, *, case_directory=None, home=None, freeze=False, accept_low=False, reason=None):
    from scripts.eval.core.draft_core import case_inputs
    from scripts.eval.lib.code_provenance import code_provenance
    from scripts.eval.core.sources import build_source_index
    from scripts.eval.scorers.update import align, docx_format, docx_model

    start = time.monotonic()
    identity = code_provenance()
    try:
        home, case, materials, gold_path = case_inputs(case_id, case_directory, home)
    except ValueError as error:
        code = str(error)
        if code == "CORE_MATERIAL_CHANGED":
            raise ExpectedError("EXPECT_SOURCE_TAMPERED") from error
        if re.fullmatch(r"(?:CORE|EVAL|PRIVATE)_[A-Z_]+", code):
            raise ExpectedError(code) from error
        raise
    historical = next(material for material in materials if material["role"] == "historical")
    if historical["ext"] != ".docx":
        raise ExpectedError("EXPECT_HISTORICAL_DOCX_REQUIRED")
    base = docx_model.read_docx(Path(historical["path"]))
    reference = docx_model.read_docx(gold_path) if gold_path else base
    cutoff = case["inputs"]["target"]["reporting_cutoff"]
    target = {"stock": cutoff, "flow": {"start": cutoff[:4] + "-01-01", "end": cutoff}}
    metric_set = json.loads((EVAL_DIR / "core" / "metric-set-core-27-v1.json").read_text(encoding="utf-8"))
    glossary = reference["glossary_terms"] if gold_path else {}
    comparison = align.compare_documents(base, reference, target=target, glossary_terms=glossary,
                                         metrics=metric_set["metrics"])
    financial = [dict(m, case_id=case_id, home=home) for m in materials if m["role"] != "historical"]
    sources = {"historical_sha256": historical["sha256"], "gold_sha256": case["gold"]["sha256"] if gold_path else None,
               "financial_sha256": sorted(m["sha256"] for m in financial)}
    source_index = build_source_index(financial, cutoff) if gold_path else None
    expected, deviations = make_expected(case_id, sources, target, comparison, source_index=source_index,
                                         format_equal=docx_format.equivalent, freeze=freeze,
                                         accept_low=accept_low, reason=reason, glossary_terms=glossary)
    expected.update(identity)
    receipt = call_store("freeze" if freeze else "draft", case_id, case_directory=case_directory, home=home,
                         payload={"expected": expected, "deviations": deviations})
    dimensions = dict.fromkeys(DIMENSIONS, 0)
    for item in expected["items"]:
        dimensions[item["dimension"]] += 1
    return {**receipt, "dimensions": dimensions, "counts": expected["counts"],
            "text_blocks_changed": len(expected.get("text_changes", [])),
            "alignment_rate": expected["alignment"]["rate"], "gold_deviations": len(deviations),
            "elapsed_seconds": round(time.monotonic() - start, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", dest="case_id", required=True)
    parser.add_argument("--case-dir", type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--accept-low-alignment", action="store_true")
    parser.add_argument("--reason")
    args = parser.parse_args(argv)
    if args.home:
        os.environ["BB_EVAL_HOME"] = str(args.home)
    try:
        validate_override(args.accept_low_alignment, args.reason)
        result = build_case(args.case_id, case_directory=args.case_dir, home=args.home, freeze=args.freeze,
                            accept_low=args.accept_low_alignment, reason=args.reason)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    except ExpectedError as error:
        print(str(error), file=sys.stderr)
        return 1
    except ImportError:
        print("EXPECT_DEPENDENCY_UNAVAILABLE", file=sys.stderr)
        return 1
    except ValueError as error:
        code = str(error)
        print(code if re.fullmatch(r"(?:CORE|DOCX|EVAL|PRIVATE|SOURCE)_[A-Z_]+", code)
              else "EXPECT_BUILD_FAILED", file=sys.stderr)
        return 1
    except Exception:
        # Underlying parsers can include actual document text and source paths in exceptions.
        print("EXPECT_BUILD_FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
