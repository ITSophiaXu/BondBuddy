"""Self-check the edited chapter with the same rules the host uses (stdlib only).

  python tools/doclint.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = HERE.parent
sys.path.insert(0, str(HERE))
from docir_lint import Sources, check_report, lint  # noqa: E402


def _data_dir(task: dict) -> Path:
    """Ledger and notes: where task.json says (shared in BondBuddy), else the workspace's data/."""
    ledger = (task.get("data") or {}).get("ledger")
    return (WS / ledger).parent if ledger else WS / "data"


def main():
    # Windows consoles default to a legacy code page; the agent reads our output as UTF-8.
    sys.stdout.reconfigure(encoding="utf-8")
    task = json.loads((WS / "task.json").read_text(encoding="utf-8"))
    rel = task["chapter"]["file"]
    base = (WS / "base" / Path(rel).name).read_text(encoding="utf-8")
    new = (WS / rel).read_text(encoding="utf-8")
    scope = set(task["scope"]["block_ids"]) if task.get("scope") else None
    errors = lint(base, new, scope, Sources.load(_data_dir(task)))
    report = WS / "out" / "report.json"
    if not report.exists():
        errors.append({"rule": "R00", "block_id": None, "message": "缺少 out/report.json"})
    else:
        try:
            errors += check_report(new, json.loads(report.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            errors.append({"rule": "R00", "block_id": None, "message": f"out/report.json 不是合法 JSON：{e}"})
    if errors:
        for e in errors:
            print(f"[{e['rule']}] {e['block_id'] or '-'}: {e['message']}")
        print(f"FAILED: {len(errors)} error(s)")
        sys.exit(1)
    print("OK")


if __name__ == "__main__":
    main()
