"""Export the public counter fields from a private guard report or delivery summary."""
import argparse
import json
from pathlib import Path
import sys


COUNT_FIELDS = {
    "detected": ("sentence", "number", "cell", "cell_number", "row"),
    "justified": ("period_window", "expired", "v16_reason"),
    "repair": ("restored_in_place", "reinserted", "period_check"),
    "keep": ("model_keep_no_material",),
}


def select_counts(data, keys):
    result = {}
    for key in keys:
        value = data[key]
        if type(value) is not int or value < 0:
            raise ValueError(f"invalid deletion count in {key}")
        result[key] = value
    return result


def export_guard(report):
    if "unit_deletions" not in report:
        return {}  # Earlier runs did not measure deletions.
    counts = report["unit_deletions"]
    if counts["mode"] not in ("off", "list_only", "revert"):
        raise ValueError("invalid deletion guard mode")
    public = {"mode": counts["mode"], **select_counts(counts, ("treated_as_rewrite", "unjustified"))}
    for group, fields in COUNT_FIELDS.items():
        public[group] = select_counts(counts[group], fields)
    if "audit_qualification" in counts["detected"]:
        public["detected"].update(select_counts(counts["detected"], ("audit_qualification",)))
    public["repair"]["not_restored"] = select_counts(counts["repair"]["not_restored"],
                                                    ("period_changed_column", "position_uncertain"))
    return {"unit_deletions": public}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = json.dumps(export_guard(json.loads(args.source.read_bytes())), indent=2) + "\n"
    if args.out:
        args.out.write_text(result, encoding="utf-8")
    else:
        sys.stdout.write(result)
