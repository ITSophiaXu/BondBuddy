"""Independent frozen-cohort accounting; never reads a candidate repair plan.

CLI: python -m bondbuddy_file_authoring.financial_regression MANIFEST ACTUAL REPORT
Paths in the private manifest are resolved relative to its directory. Actual
observations must be obtained from the final document, not a plan's expected.
"""
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path


def verify_inputs(manifest, directory):
    errors = []
    for item in manifest["artifacts"]:
        path = Path(directory) / item["path"]
        if not path.is_file():
            errors.append({"artifact": item["id"], "reason": "missing"})
        elif hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            errors.append({"artifact": item["id"], "reason": "hash_mismatch"})
    return errors


def evaluate(cohort, observations):
    """Keep every requirement, including conflicts and unlocated occurrences."""
    expected = cohort["expected"]
    ids = [row["id"] for row in expected]
    actual_ids = [row["id"] for row in observations]
    if len(set(ids)) != len(ids) or len(set(actual_ids)) != len(actual_ids):
        raise ValueError("duplicate_occurrence_id")
    if cohort["denominator"] != len(expected):
        raise ValueError("changed_cohort_denominator")
    actual = {row["id"]: row for row in observations}
    counts = dict.fromkeys(("correct", "missing", "wrong", "uncovered", "source_conflict"), 0)
    rows = []
    for row in expected:
        observed = actual.get(row["id"])
        if row.get("state") == "source_conflict":
            verdict = "source_conflict"
        elif observed is None or observed.get("state") == "unlocated":
            verdict = "uncovered"
        elif observed.get("value") is None:
            verdict = "missing"
        else:
            # Identity/period comparisons are separate from numerical equality.
            same_basis = all(observed.get(k) == row.get(k) for k in row.get("identity_fields", []))
            tolerance = Decimal(str(row.get("tolerance", "0")))
            equal = abs(Decimal(str(observed["value"])) - Decimal(str(row["value"]))) <= tolerance
            verdict = "correct" if same_basis and equal else "wrong"
        counts[verdict] += 1
        rows.append({"id": row["id"], "verdict": verdict, "expected": row, "actual": observed})
    return {"cohort": cohort["id"], "denominator": len(expected), **counts,
            "extra_observations": sorted(set(actual_ids) - set(ids)), "positions": rows}


def transitions(before, after):
    a = {r["id"]: r["verdict"] for r in before["positions"]}
    b = {r["id"]: r["verdict"] for r in after["positions"]}
    if before["cohort"] != after["cohort"] or set(a) != set(b):
        raise ValueError("different_cohorts")
    return {"repaired": [k for k in a if a[k] != "correct" and b[k] == "correct"],
            "regressed": [k for k in a if a[k] == "correct" and b[k] != "correct"],
            "unresolved": [k for k in b if b[k] not in {"correct", "source_conflict"}]}


def main(argv=None):
    manifest_path, actual_path, report_path = map(Path, argv or sys.argv[1:])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors = verify_inputs(manifest, manifest_path.parent)
    if errors:
        report = {"status": "evidence_error", "errors": errors}
    else:
        actual = json.loads(actual_path.read_text(encoding="utf-8"))
        reports = [evaluate(c, actual.get(c["id"], [])) for c in manifest["cohorts"]]
        report = {"status": "passed" if all(r["correct"] + r["source_conflict"] == r["denominator"]
                  for r in reports) else "failed", "cohorts": reports,
                  "model_generation": "not_executed", "user_acceptance": "not_executed"}
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
