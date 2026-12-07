"""Prepare a source-only direct editing workspace before the authoring session starts."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from . import numfmt
from .check import package
from .direct_financial import AMOUNT_WITH_UNIT
from .direct_table_diagnostics import DuplicateLedger, explain
from .direct_evidence import EvidenceIndex, obligations, order_inventory
from .docx_write import field_paragraphs, writable
from .finance_labels import account, compact, detect_format, scope_of, statement_of, unit_of
from .finance_ledger import build_ledger, cell_text, explicit_end, safe_material
from .finance_rules import Facts, f1
from .host_actions import mode
from .period_terms import RELATIVE_TERMS, detect_old, rewrite_period, strip_years, terms
from .read_material import _physical_cells
from .word_patch import paragraph_text, q, xml


PROTECTED = ("增信", "担保", "持有人会议", "受托管理", "违约责任", "偿债保障", "投资者保护", "发行条款", "募集资金")
DEBT = ("有息负债", "借款", "债券余额", "应付债券", "融资租赁", "长期应付款")
HEADING = re.compile(r"^第[一二三四五六七八九十百0-9]+[章节]")
SUBHEAD = re.compile(r"^[一二三四五六七八九十百]+[、.]")
RATIO = re.compile(r"占比|比例|比重|%")
DATE_COL = re.compile(r"^(?:(?:截至|于)?(?:19|20)[0-9]{2}[年./-]|[一二三四]季度)")
GLOSSARY = re.compile(r"^(?:近[一二两三]年(?:及一期)?|最近[一二两三]年(?:及一期)?|最近一期|近一期|报告期)(?:各期末|各期|期末|末|内)?$")
AMOUNT = re.compile(AMOUNT_WITH_UNIT.pattern[:-1] + r"|%|倍|次|天)")


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except Exception:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _level(node, text, styles):
    props = node.find(q("pPr"))
    if props is not None:
        outline = props.find(q("outlineLvl"))
        if outline is not None and outline.get(q("val"), "").isdigit() and int(outline.get(q("val"))) < 9:
            return 1 + int(outline.get(q("val")))
        sty = props.find(q("pStyle"))
        if sty is not None:
            key = sty.get(q("val"))
            if key in styles:
                return styles[key]
    if len(text) <= 60 and not text.endswith(("。", "；", "，")):
        if HEADING.match(text):
            return 1
        if SUBHEAD.match(text):
            return 2
    return None


def _style_map(parts):
    result = {}
    if "word/styles.xml" in parts:
        for s in xml(parts["word/styles.xml"]).iter(q("style")):
            name, level = s.find(q("name")), s.find(q("pPr") + "/" + q("outlineLvl"))
            if level is not None and level.get(q("val"), "").isdigit() and int(level.get(q("val"))) < 9:
                result[s.get(q("styleId"))] = 1 + int(level.get(q("val")))
            elif name is not None and (m := re.fullmatch(r"(?:heading|标题)\s*([1-9])", name.get(q("val"), ""), re.I)):
                result[s.get(q("styleId"))] = int(m[1])
    return result


def _headings(rows):
    columns, last = {}, -1
    for r, row in enumerate(rows[:4]):
        has_dates = any(DATE_COL.match(compact(c["text"])) and explicit_end(c["text"]) for c in row)
        sub = any(compact(c["text"]) in {"金额", "占比", "比重", "比例", "占比(%)", "%"} for c in row)
        if not (has_dates or sub):
            if last >= 0:
                break
            continue
        last = r
        for c in row:
            value = compact(c["text"])
            end = explicit_end(value) if DATE_COL.match(value) else None
            for gc in range(c["gc"], c["gc"] + c["span"]):
                if end:
                    point = bool(re.search(r"末|月底|[0-9]日$|[./-][0-9]{1,2}[./-][0-9]{1,2}$", value))
                    flow = bool(re.search(r"年度|1月?[-—–至]|上半年|前三季度|第一季度", value))
                    columns[gc] = {"gc": gc, "period": end.isoformat(), "header": c["loc"],
                                   "kind": "unknown" if point == flow else "point" if point else "flow",
                                   "sub": "amount", "label": value}
                if gc in columns and (RATIO.search(value) or "变动" in value):
                    columns[gc]["sub"] = "change" if re.search("变动|同比|增减",value) else "ratio"
                    columns[gc]["sub_label"] = value
    return list(columns.values()), last + 1


def parse_profile(parts, term, body=None, fields=None):
    if body is None: body=xml(parts["word/document.xml"]).find(q("body"))
    if fields is None: fields=field_paragraphs(body)
    styles = _style_map(parts)
    sections, tables, paragraphs, cells, defs, cover, path, recent = [], [], [], {}, {}, [], [], []
    for i, block in enumerate(body):
        if block.tag == q("p"):
            text = paragraph_text(block).strip()
            if i < 80 and (m := re.fullmatch(r"发行人(?:名称)?[：:]\s*(.+)", text)):
                cover.append(compact(m[1]))
            level = _level(block, text, styles) if text else None
            if level:
                while path and path[-1]["level"] >= level:
                    path.pop()["end"] = i
                entry = {"id": f"s{i}", "loc": f"docx/p/{i}", "title": text, "level": level,
                         "end": len(body), "path": [s["title"] for s in path] + [text]}
                entry["protected"] = any(k in s for s in entry["path"] for k in PROTECTED)
                sections.append(entry)
                path.append(entry)
            item = {"loc": f"docx/p/{i}", "text": paragraph_text(block), "sha": sha(paragraph_text(block)),
                    "section": path[-1]["id"] if path else None, "heading": bool(level),
                    "protected": bool(path and path[-1]["protected"])}
            paragraphs.append(item)
            if text:
                recent = (recent + [item])[-3:]
            continue
        if block.tag != q("tbl"):
            continue
        loc = f"docx/t/{i}"
        rows = []
        for r, row in enumerate(block.findall(q("tr"))):
            values = []
            for c, gc, span, merge, node in _physical_cells(row):
                txt = cell_text(node)
                cell = {"loc": f"{loc}/{r}/{c}", "text": txt, "sha": sha(txt), "gc": gc,
                        "span": span, "vmerge": merge, "write_error": writable(node, fields)}
                cells[cell["loc"]] = cell
                values.append(cell)
            rows.append(values)
        title = next((p for p in reversed(recent) if 0 < len(p["text"].strip()) <= 110 and
                      not p["text"].strip().endswith(("。", "；", "：", ":")) and
                      not re.match(r"^(?:金额|货币)?单位", compact(p["text"]))), None)
        caption = title["text"].strip() if title else ""
        context = [p["text"] for p in recent if len(p["text"]) <= 110 and not p["text"].endswith("。")]
        columns, headers = _headings(rows)
        top = [c["text"] for row in rows[:max(1, headers)] for c in row]
        unit, error = unit_of(*context, *top)
        scope = scope_of(" ".join([caption, *top]))
        kind = statement_of(caption) or ("debt" if any(k in caption for k in DEBT) else
                "subsidy" if "补助" in caption or "补贴" in caption else "other_income" if "其他收益" in caption else "other")
        prev_year = term.old_end.year - 1 if term else None
        comparative = any("上年同期" in c or "同比" in c or (prev_year and (d := explicit_end(c))
                          and d.year == prev_year and d.month < 12) for c in top)
        table = {"id": f"t{i}", "loc": loc, "caption": caption, "caption_loc": title["loc"] if title else None,
                 "caption_heading": title["heading"] if title else False, "section": path[-1]["id"] if path else None,
                 "protected": bool(path and path[-1]["protected"]), "section_path": [s["title"] for s in path],
                 "kind": kind, "scope": scope, "unit": unit,
                 "scope_source": ("caption" if scope_of(caption) == scope else "header") if scope else None,
                 "unit_source": ("header" if unit_of(*top)[0] == unit else "caption") if unit else None,
                 "unit_error": error, "columns": columns, "header_rows": headers, "rows": rows, "comparative": comparative}
        tables.append(table)
        glossary = bool(path and any("释义" in x["title"] for x in path)) or any("释义" in p["text"][-14:] for p in recent)
        for row in rows:
            strings = [compact(c["text"]) for c in row]
            if len(strings) == 3 and strings[1] == "指" and (glossary or
                    any(s in {"公司", "发行人", "本公司"} for s in re.split(r"[/、，,]", strings[0]))):
                for key in re.split(r"[/、，,]", strings[0]):
                    defs.setdefault(key, []).append({"loc": row[2]["loc"], "text": row[2]["text"]})
        recent = []
    form = detect_format(row[0]["text"] for tbl in tables for row in tbl["rows"] if row)
    for table in tables:
        table["format"] = form
    return sections, paragraphs, tables, cells, defs, cover


MAIN_TITLES = r"(?:资产负债表|利润表|损益表|现金流量表)"
REPORT_WORDS = r"(?:(?:最?近[一二两三四0-9]+年(?:及一期)?(?:末)?|报告期(?:内|各期末)?|[12][0-9]{3}年(?:度|末|[0-9月至、和及\-]+)?))*"


def issuer_statement(table, issuer):
    title = re.sub(r"^表[0-9一二三四五六七八九十]+(?:[.－\-—][0-9]+)*[：:]?", "", compact(table["caption"]))
    path = "/".join(table["section_path"])
    if any(w in path for w in ("备考", "模拟", "收购标的", "被合并方", "重大资产重组")):
        return False
    names = rf"(?:发行人|本公司|{re.escape(issuer)})"
    rest = rf"(?:合并|母公司|合并口径|母公司口径)?{MAIN_TITLES}(?:\(续\))?"
    if re.fullmatch(rf"{REPORT_WORDS}{names}{REPORT_WORDS}{rest}", title):
        return True
    return bool(re.fullmatch(rf"{REPORT_WORDS}{rest}", title) and
                any(w in path for w in ("发行人财务报表", "公司财务报表", "合并财务报表", "母公司财务报表")))


def applicability(data, term, definitions, cover, tables, ledger):
    base = next((m for m in data["materials"] if m.get("editing_baseline")), {})
    same = (base.get("source_information") or {}).get("relation") == "same_issuer"
    target = compact(data["target"].get("issuer_name"))
    names = cover + [compact(r["text"]) for name in ("发行人", "本公司", "公司") for r in definitions.get(name, ())]
    failures = []
    if not target or not names or not ledger["preparers"]:
        failures.append("ISSUER_UNVERIFIED")
    elif any(n != target for n in names + ledger["preparers"]):
        failures.append("ISSUER_MISMATCH")
    same = same and not failures
    dates = [d.isoformat() for r in definitions.get("最近一期", ())
             if len(re.findall(r"(?:19|20)[0-9]{2}", r["text"])) == 1 and (d := explicit_end(r["text"]))]
    selected = [t for t in tables if issuer_statement(t, target)]
    windows = [{c["period"] for c in t["columns"]} for t in selected]
    dates.extend(max(w) for w in windows if w)
    if not dates or not term:
        failures.append("SOURCE_PERIOD_UNVERIFIED")
    elif any(s != term.old_end.isoformat() for s in dates):
        failures.append("SOURCE_PERIOD_MISMATCH")
    if term and any(w != {d.isoformat() for d in term.src} for w in windows):
        failures.append("SOURCE_WINDOW_MISMATCH")
    if not term or term.new_end.isoformat() not in ledger["main_periods"]:
        failures.append("TARGET_STATEMENT_MISSING")
    return {"same_issuer": same, "relation": (base.get("source_information") or {}).get("relation"),
            "transition": term.transition if term else "other",
            "venue": (data["target"].get("market") or "").upper() or None,
            "verify_failures": failures, "host_rules": bool(same and term and term.transition == "replace_latest" and not failures)}


def _op(cell, new, action, proof):
    return {"location": cell["loc"], "old": cell["text"], "new": new, "sha": cell["sha"], "rule": action, "proof": proof}


def plan_table(t, term, facts, write_check):
    if not t.get("issuer_statement"):
        return [], "F1_NOT_ISSUER_STATEMENT"
    old, new = term.old_end.isoformat(), term.new_end.isoformat()
    targets = [c for c in t["columns"] if c["period"] == old]
    if not targets or t["comparative"]:
        return [], "F1_COMPARATIVE_COLUMN" if t["comparative"] else "NO_OLD_COLUMN"
    if any(c["sub"] != "amount" for c in targets):
        return [], "DERIVED_SUBCOLUMN"
    if not t["scope"] or not t["unit"] or t["format"] is None or t["protected"]:
        return [], "F1_CONTEXT"
    historic = [c for c in t["columns"] if c["period"] != old and c["sub"] == "amount"]
    body = t["rows"][t["header_rows"]:]
    mapped = [{c["gc"]: c for c in row} for row in body]
    candidate, header_cells, any_values = [], {}, False
    lookup = {c["loc"]: c for row in t["rows"][:t["header_rows"]] for c in row}
    for col in targets:
        header = lookup[col["header"]]
        changed, reason = rewrite_period(header["text"], term)
        unsafe=write_check(header,changed) if changed is not None else reason
        if changed is None or unsafe or mode("F2") != "write" or mode("F1") != "write":
            return [], reason or unsafe or "HOST_ACTION_NOT_WRITABLE"
        header_cells[header["loc"]] = _op(header, changed, "F2", {"group": col["header"]})
        display = [row[col["gc"]]["text"] for row in mapped if col["gc"] in row]
        for row in mapped:
            cell = row.get(col["gc"])
            if cell is None:
                return [], "F1_GRID_UNCERTAIN"
            if not cell["text"].strip():
                continue
            if cell["span"] != 1 or 0 not in row:
                return [], "F1_GRID_UNCERTAIN"
            row_account = account(row[0]["text"], t["format"])
            if not row_account or col["kind"] != ("point" if row_account[1] == "balance_sheet" else "flow"):
                return [], "F1_PERIOD_SEMANTICS"
            anchors = [(h["period"], row[h["gc"]]["text"]) for h in historic if h["gc"] in row and h["kind"] == col["kind"]]
            value, proof = f1(row[0]["text"], t, anchors, new, facts, cell["text"], display)
            if value is None:
                return [], proof
            if unsafe:=write_check(cell,value):
                return [],unsafe
            any_values = True
            if value != cell["text"]:
                candidate.append(_op(cell, value, "F1", dict(proof,group=col["header"])))
    return (candidate + list(header_cells.values()), None) if any_values else ([], "F1_EMPTY")


def prepare(root, started=None, route_context=None):
    now = started or datetime.now(timezone.utc)
    data = json.loads((root / "input.json").read_text(encoding="utf-8"))
    baseline = safe_material(root, data["baseline_path"])
    digest = hashlib.sha256(baseline.read_bytes()).hexdigest()
    if digest != data.get("baseline_sha256"):
        raise ValueError("BASELINE_HASH_MISMATCH")
    try:
        term = terms(data)
    except ValueError:
        term = None
    scratch = root / "scratch"
    diagnostic_rows = {}
    ledger = build_ledger(root, data, diagnostic_rows=diagnostic_rows)
    facts = Facts(ledger)
    duplicates = DuplicateLedger(facts, diagnostic_rows)
    save(scratch / "ledger-dup-report.json", {"version": "ledger-dup-report-v1", "groups": duplicates.groups})
    from .locmap import enumerate_locations
    parts=package(baseline)
    raw=xml(parts["word/document.xml"]).find(q("body"))
    fields=field_paragraphs(raw)
    nodes=dict(enumerate_locations(raw))
    def write_check(item,value):
        return writable(nodes[item["loc"]],fields,item["text"],value)
    sections, pars, tables, cells, defs, cover = parse_profile(parts, term, raw, fields)
    applicable = applicability(data, term, defs, cover, tables, ledger)
    from .finance_shadow import financial_shadows
    for t in tables:
        t["issuer_statement"] = issuer_statement(t, compact(data["target"].get("issuer_name")))
    shadows = financial_shadows(tables, ledger, term.new_end.isoformat() if term else None)
    save(scratch/"shadow-rules.json",shadows)
    plan, items, groups, reports, by_loc = [], [], [], [], {}
    parmap = {p["loc"]: p for p in pars}
    def item(item_type, loc, section, priority, **extra):
        entry = {"id": f"I{len(items)+1:05d}", "type": item_type, "loc": loc, "section": section,
                 "priority": priority, "host": "model", **extra}
        items.append(entry)
        by_loc[loc] = entry
        return entry
    for s in sections:
        if s["protected"]:
            item("protected_section", s["loc"], s["id"], None, host="keep")
    for p in pars:
        content = p["text"]
        has_amount = bool(AMOUNT.search(strip_years(content)))
        relative = bool(RELATIVE_TERMS.search(content))
        if (term and detect_old(content, term)) or (relative and has_amount):
            item("period_check" if term and term.transition != "replace_latest" else "period_text",
                 p["loc"], p["section"], "H" if relative and has_amount else "M" if has_amount else "L",
                 has_amount=has_amount, relative=relative, protected=p["protected"], heading=p["heading"])
    for key, entries in defs.items():
        if not GLOSSARY.fullmatch(key) or not term:
            continue
        for entry in entries:
            cell = cells[entry["loc"]]
            if cell["loc"] in by_loc or not detect_old(cell["text"], term):
                continue
            task = item("definition", cell["loc"], None, "H", term=key)
            if applicable["host_rules"] and mode("F7-glossary") == "write":
                value, _ = rewrite_period(cell["text"], term)
                if value is not None and not write_check(cell,value):
                    plan.append(_op(cell, value, "F7-glossary", {"term": key}))
                    task.update(host="final", priority=None)
    citations = defaultdict(list)
    for p in pars:
        txt = p["text"]
        if not (term and AMOUNT_WITH_UNIT.search(txt)) or RELATIVE_TERMS.search(txt) or detect_old(txt, term):
            continue
        if re.search(r"(?:19|20)[0-9]{2}年", txt):
            continue
        vals = {numfmt.convert(numfmt.numeric(m[1], amount_column=True), m[2], "元")
                for m in AMOUNT_WITH_UNIT.finditer(strip_years(txt))}
        if vals:
            citations[p["section"]].append((p, vals))
    for table in tables:
        old_col = bool(term and any(c["period"] == term.old_end.isoformat() for c in table["columns"]))
        if not old_col and table["kind"] not in {"debt", "subsidy", "other_income"}:
            continue
        action = {"append": "table_add_period", "window_shift": "table_roll_window"}.get(applicable["transition"], "stale_table")
        prio = "H" if table["kind"] in {"debt", "balance_sheet", "income_statement", "cash_flow"} else "M"
        task = item(action, table["loc"], table["section"], prio, kind=table["kind"], caption=table["caption"])
        ops, reason = plan_table(table, term, facts, write_check) if applicable["host_rules"] else ([], "HOST_RULES_UNVERIFIED")
        caption = parmap.get(table["caption_loc"])
        caption_task = by_loc.get(table["caption_loc"])
        has_caption = bool(term and caption and not caption["heading"] and detect_old(caption["text"], term))
        if has_caption and not caption_task:
            caption_task = item("caption", caption["loc"], table["section"], prio)
        # A dated caption must refer to the same table even when its cells are deferred.
        if has_caption:
            rewritten, refused = rewrite_period(caption["text"], term)
            if ops and rewritten and not AMOUNT.search(caption["text"]) and mode("F7-caption") == "write" and not write_check(caption,rewritten):
                ops.append(_op(caption, rewritten, "F7-caption", {"table": table["loc"]}))
            else:
                reason = reason or refused or "CAPTION_NEEDS_MODEL"
        rows = table["rows"][table["header_rows"]:]
        # Cite only unambiguous original row-label AND original amount occurrences in the same section.
        latest_cols = {c["gc"] for c in table["columns"] if term and c["period"] == term.old_end.isoformat() and c["sub"] == "amount"}
        amounts = {numfmt.convert(amount, table["unit"], "元") for row in rows for v in row
                   if table["unit"] and v["gc"] in latest_cols and
                   (amount := numfmt.numeric(v["text"], amount_column=True)) not in (None, 0)}
        refs = []
        for p, values in citations.get(table["section"], ()):
            if amounts & values:
                ref = by_loc.get(p["loc"]) or item("table_citation", p["loc"], p["section"], prio, has_amount=True)
                refs.append(ref)
        members = [task] + ([caption_task] if has_caption and caption_task else []) + refs
        if len(members) > 1:
            group = {"id": "G" + table["id"][1:], "members": [{"id": it["id"], "locs": [it["loc"]]} for it in members]}
            groups.append(group)
        if ops and not refs and not reason:
            plan.extend(ops)
            task.update(host="final", priority=None)
            if has_caption and caption_task:
                caption_task.update(host="final", priority=None)
        elif ops:
            save(scratch / "prefill" / ("G" + table["id"][1:] + ".json"), {"operations": ops})
        decision = "final" if task["host"] == "final" else "prefill" if ops else "blocked"
        report = explain(table, term, duplicates, write_check, applicable, ledger["formats"], prio,
                         decision, reason or ("DEPENDENCY_GROUP" if refs else "FINAL"))
        report["operations"] = len(ops)
        reports.append(report)
        if action == "stale_table":
            task["host_reason"] = report["reason"]
    end = term.new_end.isoformat() if term else None
    disclosure = obligations(pars, ledger, applicable["venue"], end)
    for obligation, title in (("O1", "地方政府补贴金额及占净利润比例"), ("O2", "其他收益变动分析"), ("O3", "政府补助依赖风险")):
        if obligation == "O1" and disclosure["applicable"] == "not_applicable":
            continue
        proven = obligation == "O1" and disclosure["applicable"] == "proven"
        item("obligation", obligation, None, "H" if proven else "M", obligation=obligation,
             title=title, **(disclosure if obligation == "O1" else {"applicable": "review", "facts": disclosure["facts"]}))
    # Non-header dates inside narrative cells need their own disposition, even outside a dated table.
    for table in tables:
        for row in table["rows"][table["header_rows"]:]:
            for c in row:
                if term and c["loc"] not in by_loc and detect_old(c["text"], term):
                    has_amount = bool(AMOUNT.search(strip_years(c["text"])))
                    item("period_text" if term.transition == "replace_latest" else "period_check", c["loc"],
                         table["section"], "M" if has_amount else "L", has_amount=has_amount, protected=table["protected"])
    groups, ordered = order_inventory(items, groups)
    evidence = EvidenceIndex(ledger, end)
    table_map = {t["loc"]: t for t in tables}
    for it in items:
        if it["priority"]:
            p = parmap.get(it["loc"]) or cells.get(it["loc"])
            t = table_map.get(it["loc"])
            pack = evidence.make(it, p, t)
            if "host_reason" in it:
                pack["host_reason"] = it["host_reason"]
            if t:
                for candidate in shadows.get(t["id"],[]):
                    if candidate.get("value") is None: continue
                    pack.setdefault("shadow_candidates",[]).append(candidate)
                    if len(json.dumps(pack,ensure_ascii=False).encode("utf-8"))>16_000:
                        pack["shadow_candidates"].pop()
                        break
            it.update(evidence=f"evidence/{it['id']}.json", excerpt=(p["text"] if p else it.get("caption") or it.get("title",""))[:160])
            if p:
                it["sha"] = p["sha"]
            save(scratch / it["evidence"], pack)
    save(scratch / "groups.json", {"groups": groups})
    save(scratch / "ordered.json", {"ids": ordered})
    model_items = [it for it in items if it["priority"]]
    high = [it for it in model_items if it["priority"] == "H"]
    def estimate(queue):
        return round(float(os.getenv("BB_DIRECT_EST_BASE", "20")) + float(os.getenv("BB_DIRECT_EST_ITEM", "1")) * len(queue)
                     + float(os.getenv("BB_DIRECT_EST_TABLE", "3")) * sum(it["type"].endswith("table") or it["type"].startswith("table_") for it in queue))
    est, est_high = estimate(model_items), estimate(high)
    step = float(os.getenv("BB_DIRECT_STEP_SECONDS") or "0")
    if step <= 0 or est * step <= 380 * 6.6 and est_high * step <= 318 * 6.6:
        tier, minutes = "T1", 50
    elif est * step <= 600 * 6.6 and est_high * step <= 509 * 6.6:
        tier, minutes = "T2", 80
    else:
        tier, minutes = "T3", 120
    complexity = {"model_items": len(model_items), "model_items_high": len(high), "est_requests": est,
                  "est_requests_high": est_high, "tier": tier, "minutes": minutes}
    if os.getenv("BB_DIRECT_ROUTE_PROFILE") == "1":
        from .route_profile import profile_queue
        complexity.update(profile_queue(model_items, high, est, est_high, route_context))
        tier, minutes = complexity["tier"], complexity["minutes"]
    deadline = now + timedelta(minutes=minutes)
    save(scratch / "direct-profile.json", {"version": "direct-profile-v1", "baseline_sha256": digest,
         "sections": sections, "tables": [{k: v for k, v in t.items() if k != "rows"} | {"rows": len(t["rows"])} for t in tables],
         "applicability": applicable, "definitions": defs, "complexity": complexity})
    save(scratch / "direct-content.json", {"paragraphs": pars, "tables": tables})
    save(scratch / "ledger.json", ledger)
    inventory = {"version": "direct-inventory-v1", "items": items, "dependency_groups": groups,
                 "old_end": term.old_end.isoformat() if term else None, "new_end": term.new_end.isoformat() if term else None}
    if os.getenv("BB_DIRECT_READ_GUARD") == "1":
        save(scratch / ".inventory-full.json", inventory)
        inventory = {"version":"direct-inventory-summary-v1","by_type":dict(Counter(i["type"] for i in items)),
                     "by_priority":dict(Counter(i["priority"] or "host" for i in items)),"next":"用 read --next-batch 领取"}
    save(scratch / "update-inventory.json", inventory)
    save(scratch / "host-plan.json", {"version": "direct-batch-v1", "operations": plan})
    save(scratch / "host-plan-report.json", {"version": "host-plan-report-v2", "tables": reports,
                                               "reasons": dict(Counter(x["reason"] for x in reports))})
    save(scratch / "worklist-state.json", {"version": "direct-state-v1", "items": {i["id"]: {"disposition":
         "host_final" if i["host"] == "final" else "keep_no_material", "reason": "protected"} for i in items if not i["priority"]}})
    save(scratch / ".clock", {"tier": tier, "t0": now.isoformat(), "model_deadline": deadline.isoformat(),
            "resume_card":os.getenv("BB_DIRECT_RESUME_CARD") == "1",
         "wrapup_at": (deadline - timedelta(minutes=12)).isoformat()})
    return {"ok": True, "host_ops": len(plan), "inventory": len(items), "complexity": complexity,
            "verification": applicable["verify_failures"], "soft_stop_at": deadline.isoformat()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--started",type=datetime.fromisoformat)
    p.add_argument("--route-context", type=json.loads)
    args = p.parse_args()
    print(json.dumps(prepare(args.root.resolve(),args.started,args.route_context), ensure_ascii=False))


if __name__ == "__main__":
    main()
