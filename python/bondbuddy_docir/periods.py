"""Period mapping: base periods (from the prospectus' financial tables) -> target periods (from user input)."""
from __future__ import annotations

import calendar
import re
from collections import Counter
from datetime import date

from .util import norm_space

INTERIM_RE = re.compile(r"(\d{4})年(?:1|01)?[-—～~]+(\d{1,2})月|(\d{4})年(\d{1,2})月(?:末|\d{1,2}日)")
ANNUAL_RE = re.compile(r"(\d{4})年(?:度|末|12月31日)")


def _end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def labels_for(kind: str, y: int, m: int = 12) -> list[str]:
    if kind == "annual":
        return [f"{y}年度", f"{y}年末", f"{y}年12月31日", f"{y}年12月末"]
    d = _end(y, m)
    return [f"{y}年1-{m}月", f"{y}年{m}月末", f"{y}年{m}月{d.day}日", f"{y}年1～{m}月", f"{y}年1—{m}月"]


def _entry(kind: str, y: int, m: int = 12) -> dict:
    d = _end(y, m)
    return {"kind": kind, "year": y, "month": m, "end": d.isoformat(), "labels": labels_for(kind, y, m)}


def detect_base_periods(table_header_cells: list[str]) -> dict:
    """table_header_cells: texts of header-row cells from the financial chapter tables."""
    interim, annual = Counter(), Counter()
    for raw in table_header_cells:
        s = norm_space(raw)
        for m in INTERIM_RE.finditer(s):
            y, mo = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            if int(mo) != 12:
                interim[(int(y), int(mo))] += 1
        for m in ANNUAL_RE.finditer(s):
            annual[int(m.group(1))] += 1
    top = max(annual.values(), default=0)
    years = sorted([y for y, c in annual.items() if c >= max(2, 0.3 * top)], reverse=True)
    latest_interim = max(interim, key=lambda k: (k[0], k[1], interim[k])) if interim else None
    if latest_interim and years and latest_interim[0] <= years[0]:
        latest_interim = None          # an interim older than the newest annual is a comparative column
    periods = ([_entry("interim", *latest_interim)] if latest_interim else []) + [_entry("annual", y) for y in years[:3]]
    return {"periods": periods, "evidence": {"interim": {f"{k[0]}-{k[1]:02d}": v for k, v in interim.items()},
                                              "annual": dict(annual)}}


def build_mapping(base: dict, latest_year: int, latest_month: int) -> dict:
    bp = base["periods"]
    if not bp:
        raise ValueError("E-PERIOD-UNKNOWN: 未能从历史募集书识别报告期")
    base_annual = [p for p in bp if p["kind"] == "annual"]
    base_interim = next((p for p in bp if p["kind"] == "interim"), None)
    newest_base = max(p["end"] for p in bp)
    target_end = _end(latest_year, latest_month).isoformat()
    if target_end <= newest_base:
        raise ValueError("E-PERIOD-UNKNOWN: 目标最新报告期不晚于历史募集书报告期")
    n_annual = len(base_annual)
    if latest_month == 12:
        target = [_entry("annual", latest_year - i) for i in range(n_annual)]
    else:
        newest_annual = latest_year - 1
        target = [_entry("interim", latest_year, latest_month)] + [_entry("annual", newest_annual - i) for i in range(n_annual)]
    mode = "rolling" if base_annual and target[-1]["year"] == base_annual[-1]["year"] and latest_month != 12 else "cross_year"
    base_years = {p["year"] for p in base_annual}
    mapping = []
    src = ([base_interim] if base_interim else []) + base_annual
    tgt = list(target)
    if base_interim and latest_month == 12:
        mapping.append({"from": base_interim, "to": None, "action": "remove", "values_from": None})
        src = base_annual
    elif not base_interim and latest_month != 12:
        mapping.append({"from": None, "to": tgt[0], "action": "add_new_data", "values_from": None})
        tgt = tgt[1:]
    by_year = {p["year"]: p for p in base_annual}
    for s, t in zip(src, tgt):
        reuse = t["kind"] == "annual" and t["year"] in base_years
        mapping.append({"from": s, "to": t, "action": "reuse_base" if reuse else "new_data",
                        "values_from": by_year[t["year"]] if reuse else None})
    return {"schema_version": "1.0", "mode": mode, "base_periods": bp, "target_periods": target,
            "mapping": mapping,
            "keep_values_for": [m["to"]["labels"][0] for m in mapping if m["action"] == "reuse_base"],
            "evidence": base.get("evidence", {})}
