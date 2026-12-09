"""Trace reported numbers to dated, scoped, registered financial source locations."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.eval.core import sources, draft_core
from scripts.eval.scorers.update.docx_model import read_docx
from scripts.eval.scorers.update import numbers, periods
from scripts.eval.evidence.numeric_notes import supplement_notes
from scripts.eval.evidence import numeric_table


def _period(value):
    if isinstance(value, dict):
        return tuple(sorted((k, v) for k, v in value.items() if k in {"start", "end"} and v))
    return (("end", value),) if value else ()


def _unit(value):
    return sources.UNITS.get(value, value)


def _convert(value, origin, destination):
    origin, destination = _unit(origin), _unit(destination)
    if value is None or not origin or not destination:
        return None
    raw = sources.number(value)
    if raw is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 650
        if origin == destination:
            return Decimal(raw)
        if origin in sources.MONEY and destination in sources.MONEY:
            return Decimal(raw).scaleb(sources.MONEY[origin] - sources.MONEY[destination])
    return None


def _display_equal(value, target):
    raw = sources.number(target.get("value"))
    if value is None or raw is None:
        return False
    places = target.get("decimal_places")
    if places is None:
        places = max(0, -Decimal(raw).as_tuple().exponent)
    if type(places) is not int or not 0 <= places <= 100:
        return False
    with localcontext() as ctx:
        ctx.prec = 650
        unit = Decimal(1).scaleb(-places)
        return value.quantize(unit, rounding=ROUND_HALF_UP) == Decimal(raw)


def _ref(record):
    keys = ("material_sha256", "location", "label", "value", "unit", "subject", "basis", "period", "statement", "note_account",
            "qualifier", "identity_evidence")
    return {k: record[k] for k in keys if k in record}


def _canon_label(raw):
    text = sources.compact(raw)
    text = re.sub(r"\((?:单位[:：]?)?(?:人民币)?(?:亿元|万元|元|%|倍)\)$", "", text)
    text = re.sub(r"^\*+(?=[\u3400-\u9fffA-Za-z])", "", text)
    # Editorial particles in cash-flow statement names leave direction, activity and restrictions intact.
    if "现金" in text or "税费返还" in text:
        text = text.replace("以及", "及")
        text = re.sub(r"(收到|支付)的(?=现金|税费返还|(?:其他)?与(?:经营|投资|筹资)活动有关的现金)", r"\1", text)
        text = re.sub(r"(借款|贷款|投资|债券|股利|利息|商品|劳务|收益|资产|债务)所(?=收到|收回|支付)", r"\1", text)
        text = re.sub(r"((?:经营|筹资|投资)活动)产生的(?=现金流[入出](?:小计|合计)$)", r"\1", text)
    return sources.account(text)


def build_numeric_context(facts, *, formulas=(), aliases=None):
    """Build an identity lookup from dated and located records. Aliases are explicit."""
    known = {_canon_label(label): key for key, labels in sources.LABELS.items() for label in (key, *labels)}
    for primary, alternates in (aliases or {}).items():
        key = known.get(_canon_label(primary), _canon_label(primary))
        for label in (primary, *alternates):
            known[_canon_label(label)] = key
    buckets = defaultdict(list)
    for record in facts:
        if record.get("location") and record.get("label") and record.get("value") is not None:
            label = _canon_label(record["label"])
            buckets[known.get(label, label)].append(record)
    by_formula = defaultdict(list)
    for rule in formulas:
        label = _canon_label(rule["label"])
        by_formula[known.get(label, label)].append(rule)
    return dict(buckets=buckets, formulas=by_formula, aliases=known, material_receipts={},
                target_doc={}, output_doc={}, positions={}, entities={})


def _labelled(context, label):
    canonical = _canon_label(label)
    return context["aliases"].get(canonical, canonical)


def _identical(target, source):
    return (bool(target.get("subject") and target.get("basis") and _period(target.get("period")))
            and sources.compact(target["subject"]) == sources.compact(source.get("subject"))
            and target["basis"] == source.get("basis")
            and _period(target["period"]) == _period(source.get("period"))
            and (not source.get("note_account") or source["note_account"] in target.get("note_topics", ()))
            and (not target.get("statement") or target["statement"] in {source.get("statement"), source.get("for_statement")}))


def _fact(raw):
    return dict(raw, location=raw.get("locator"), subject=raw.get("entity"), basis=raw.get("scope"))


class _PeriodsIndex(sources.SourceIndex):
    """The standard source reader also sees dated comparative cells; retain their locators."""
    def __init__(self, cutoff):
        super().__init__(cutoff)
        self.records = {}

    def add(self, source):
        super().add(source)
        self.records[(source["material_sha256"], source["locator"])] = source


def _doc_index(doc):
    by_location = {}
    titles = draft_core.disclosure_table_titles(doc)
    for table in doc["tables"]:
        origin = table["locator"]
        physical_title = titles.get((origin["part"], origin["table"]), {}).get("text", "")
        columns = numeric_table.columns(table, doc.get("glossary_terms", {}))
        measure_group = ""
        for row in table["rows"]:
            if re.match(r"^\s*[一二三四五六七八九十]+[、.．]",row.get("label","")):
                measure_group = row["label"]
            row = dict(row, measure_group=measure_group)
            for cell in row["cells"]:
                loc = cell["locator"]
                col = columns.get(cell["col_start"], {})
                by_location[(loc["part"], loc["table"], loc["row"], loc["cell"])] = (table, row, col, physical_title)
    for p in doc["paragraphs"]:
        loc = p["locator"]
        by_location[(loc["part"], loc["paragraph"])] = p
    return by_location


def _site(locator):
    if not isinstance(locator, dict):
        return None
    if all(k in locator for k in ("part","table","row","cell")):
        return tuple(locator[k] for k in ("part","table","row","cell"))
    if all(k in locator for k in ("part","paragraph","start","end")):
        return tuple(locator[k] for k in ("part","paragraph","start","end"))
    return None


def _scope(texts):
    for text in texts:
        text = sources.compact(text)
        if text:
            scope = sources.scope_of(text)
            if scope:
                return scope
            if re.search("合并", text) and re.search("母公司|本部|单体|个别", text):
                return None
    return None


def _declared_financial_basis(document):
    """Only a document-wide, explicitly qualified financial reporting policy is inheritable."""
    found = []
    for para in document.get("paragraphs", []):
        for sentence in re.split("[。；;！？!?]", para["text"]):
            if not (re.search(r"本(?:募集说明书|报告|文件|说明书|招股说明书)", sentence)
                    and re.search(r"除.{0,15}(?:另有|另行|特别|特殊)|(?:如|若|在)?(?:无|未作|没有)(?:另行|特别|特殊)(?:说明|注明|指明)", sentence)):
                continue
            match = re.search(r"(?:财务(?:数据|指标|信息|报表)(?:[、和及与](?:财务)?(?:数据|指标|信息|报表))*)"
                              r"(?:均|皆|统一|一律|均以)?(?:采用|按照|按|为|以)(?:发行人)?(合并|母公司)(?:财务报表|报表)?口径", sentence)
            if match:
                found.append({"basis":sources.scope_of(match[1]), "location":para["locator"], "statement":sentence.strip()})
    return found[0] if found and len({d["basis"] for d in found}) == 1 else None


def _apply_financial_basis(target, context, side, headings):
    declaration = context.get(side + "_basis_declaration")
    if target.get("basis") or not declaration or not target.get("subject") or target.get("qualifier"):
        return
    label = _labelled(context, target.get("label"))
    text = " ".join(headings)
    if (not label or label not in context["buckets"] and label not in context["aliases"].values()
            or not re.search(r"财务(?:会计|信息|数据|指标|分析|报表)|资产负债表|现金流量表|利润表", text)
            or re.search(r"备考|预测|模拟|同行|担保人|增信机构|子公司|合营|联营|母公司|本部|合并", text)):
        return
    target["basis"] = declaration["basis"]
    target.setdefault("identity_evidence", {})["basis_declaration"] = declaration


def _header_period(column, glossary):
    text = column.get("header", "")
    tokens = periods.scan_periods(text, glossary_terms=glossary)
    if tokens:
        distinct = {_period(t.get("period")) for t in tokens}
        if len(distinct) == 1 and () not in distinct:
            return tokens[0]["period"]
        return None
    options = column.get("periods") or ([column["period"]] if column.get("period") else [])
    return options[0] if len(options) == 1 else None


def _native_context(row, frozen, context, side):
    anchor = row.get("source_anchor") or frozen.get("anchor") or {}
    loc = row.get("output_locator") if side == "output" else row.get("gold_locator")
    site = _site(loc)
    table_site = site and "table" in loc
    node = context[side + "_doc"].get(site if table_site else site[:2] if site else None)
    label = anchor.get("row_label") or anchor.get("metric_label")
    period = (anchor.get("column") or {}).get("period") or anchor.get("period")
    # The diagnostic sidecar carries source-scale and display-scale amounts separately.
    value = row.get("display_value") if side == "target" and "display_value" in row else row.get("value")
    if value is not None:
        value = sources.number(value)
    result = dict(label=label, period=period, location=loc, value=value, unit=row.get("unit"),
                  decimal_places=row.get("decimal_places"), basis=None, subject=None)
    if not node:
        return result
    entities = context["entities"]
    if table_site:
        table, doc_row, col, title = node
        label = doc_row["label"]
        header = col.get("header", "")
        statement = sources.statement_kind(title or table.get("title") or table.get("caption", ""))
        period = _header_period(col, context.get(side + "_glossary", {}))
        section = table.get("section", [])
        basis = _scope([header, title, table.get("title"), table.get("caption"), *reversed(section)])
        position = dict(kind="table_cell", anchor=dict(section=section, table_caption=table.get("caption", ""),
                          row_label=label,column={"header": header}), disclosure_title={"text":title})
        result.update(label=label, period=period, basis=basis, statement=statement,
                      note_topics={sources.account(s) for s in [title,table.get("caption"),*section] if s})
        # A subdivision, ownership share, ageing band or impairment column changes
        # the financial identity even if the primary row label is a statement account.
        headers = [header, *col.get("header_parts", [])]
        qualified = re.search("坏账|账龄|净额|原值|跌价|减值|计提|准备金|占比|比例|占.*比重", " ".join(headers))
        table_scope = " ".join(x for x in [title, table.get("title"), table.get("caption"), *section] if x)
        subset = re.search(r"有息(?:债务|负债)|(?:使用权)?受限资产|(?:质押|抵押)资产", table_scope)
        for restriction in (qualified, subset):
            if restriction and restriction[0] not in str(label):
                result["qualifier"] = restriction[0]
                break
        if entities.get("issuer") and draft_core.issuer_disclosure(position, entities, basis):
            result["subject"] = entities["issuer"]
        if side == "target":
            physical = _physical_amount(loc, context, side)
            if physical:
                result.update(physical)
                if re.fullmatch(r"(?:邮政编码|邮编)[：:]?", str(label).strip()):
                    result.update(value=None, unit=None, read_reason="printed_postal_identifier")
                elif not physical.get("unit"):
                    result.setdefault("read_reason","printed_table_measure_or_unit_undetermined")
            else:
                cell = next((c for c in doc_row["cells"] if _site(c.get("locator")) == site), {})
                printed = cell.get("text", "").strip()
                result["value"] = None
                result["read_reason"] = ("blank_target_cell" if not printed else "nonmonetary_dash"
                                         if printed in numbers.CELL_ZERO_SYMBOLS else "no_numeric_amount_at_target_cell")
            _apply_financial_basis(result, context, side, [title, table.get("caption", ""), *section])
    elif side == "target":
        physical = _physical_amount(loc, context, side)
        if physical:
            result.update(physical)
            if not physical.get("unit"):
                result["read_reason"] = "narrative_value_without_a_bound_display_unit"
        else:
            result.update(value=None, read_reason="no_numeric_token_at_target_span")
        result.update(label=None, period=None, basis=None, subject=None)
        _read_narrative_identity(result, node, context, side, anchor_label=label)
        _apply_financial_basis(result, context, side, node.get("section", []))
    return result


def _spreadsheet_candidates(data, sha):
    for sheet, rows, percentages in sources._workbook(data):
        meta = sources._table_meta(sheet, rows)
        index_columns = {c for _,cells in rows[:12] for c,v in cells.items()
                         if sources.compact(v) in {"行次", "行号", "序号", "项目编号", "代码", "编号"}}
        for rownum, cells in rows:
            # Financial statements can print two independent sets of accounts side by side.
            # A label owns its following amount columns only up to the next printed label.
            labels = []
            for col in sorted(cells, key=lambda c: (len(c), c)):
                value = cells[col]
                if (col not in index_columns and re.search(r"[\u3400-\u9fff]", value) and len(value)<=120
                        and sources._cell_amount(value,meta.get("unit"))[0] is None):
                    labels.append((col,value))
            for i,(label_col,label) in enumerate(labels):
                label_at = f"{sheet}!{label_col}{rownum}"
                shared = {"material_sha256":sha, "label":sources.account(label),"label_location":label_at,
                          "subject":meta.get("entity"),"basis":meta.get("scope")}
                next_col = labels[i+1][0] if i+1<len(labels) else None
                amounts = []
                for col, raw in cells.items():
                    key = (len(col),col)
                    if (key <= (len(label_col),label_col) or next_col and key >= (len(next_col),next_col)
                            or col in index_columns or meta["columns"] and col not in meta["columns"]):
                        continue
                    unit = "PERCENT" if (rownum,col) in percentages else meta.get("unit")
                    amount, unit = sources._cell_amount(raw,unit)
                    if amount is not None:
                        amounts.append({**shared,"value":amount,"unit":unit,"location":f"{sheet}!{col}{rownum}",
                                        "period":meta["columns"].get(col)})
                yield from amounts or [{**shared,"value":None,"location":label_at}]


def _word_candidates(doc, sha):
    for table in doc["tables"]:
        columns = {c["index"]:c for c in table["columns"]}
        for row in table["rows"]:
            if not row.get("label") or not row["cells"]:
                continue
            label = _canon_label(row["label"])
            label_cell = None
            for cell in sorted(row["cells"], key=lambda c: c["col_start"]):
                text = cell["text"].strip()
                if label and _canon_label(text) == label:
                    label_cell = cell
                    continue
                if label_cell is None or not text:
                    continue
                col = columns.get(cell["col_start"], {})
                if re.fullmatch(r"行次|行号|序号|编号|代码", sources.compact(col.get("header", ""))):
                    continue
                printed = numeric_table.printed_units(row,col)
                if len(printed) > 1:
                    continue
                unit = numeric_table.unit(table,row,col,cell,table.get("title",""),printed=printed)
                amount,unit = sources._cell_amount(text,unit)
                if amount is not None:
                    yield {"material_sha256":sha,"label":sources.account(label_cell["text"]),"value":amount,"unit":unit,
                           "label_location":label_cell["locator"],"location":cell["locator"],"period":col.get("period")}
                elif re.search(r"[\u3400-\u9fff]", text):
                    label_cell = None


def _partial_row_evidence(target, context):
    term = _canon_label(target.get("label"))
    if len(term)<2:
        return [], []
    raw_hits, qualified_hits = [], []
    target_unit = _unit(target.get("unit"))
    for source in context.get("unscoped_rows", ()):
        if term not in source["label"]:
            continue
        compatible = (not source.get("period") or not target.get("period")
                      or _period(source["period"]) == _period(target["period"]))
        compatible &= not (source.get("basis") and target.get("basis") and source["basis"]!=target["basis"])
        compatible &= not (source.get("subject") and target.get("subject")
                            and sources.compact(source["subject"])!=sources.compact(target["subject"]))
        # An unknown source unit cannot establish the same displayed value.
        units = [source["unit"]] if source.get("unit") else []
        possible_units = [u for u in units if _display_equal(_convert(source["value"],u,target_unit),target)]
        candidate = {**_ref(source), "label_location":source["label_location"], "same_row_display_units":possible_units,
                     "known_identity_compatible":compatible}
        raw_hits.append(candidate)
        if (compatible and possible_units and term != _canon_label(source["label"])
                and Decimal(sources.number(target["value"])) != 0):
            qualified_hits.append(candidate)
    return raw_hits, qualified_hits


def build_material_context(materials, target_cutoff, target_docx, historical_docx=None, *,
                           core_path=None, output_docx=None, formulas=()):
    """Read the actual source attachments and physical target/old/output document positions."""
    source_rows, receipts, unscoped_rows = [], {}, []
    for entry in materials:
        if entry.get("role") not in draft_core.FINANCIAL_ROLES:
            continue
        data = Path(entry["path"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != entry.get("sha256"):
            raise ValueError("NUMERIC_MATERIAL_HASH_MISMATCH")
        idx = _PeriodsIndex(target_cutoff)
        ext = entry["ext"].lower()
        if ext == ".xlsx":
            sources._index_xlsx(idx, sha, data)
            unscoped_rows.extend(_spreadsheet_candidates(data,sha))
        elif ext == ".docx":
            sources._index_notes(idx, sha, data)
        else:
            regular = sources.build_source_index([entry], target_cutoff)
            idx.records.update(regular._locations)
        records = list(idx.records.values())
        if ext == ".docx" and entry.get("role") == "notes":
            note_doc = read_docx(entry["path"])
            records.extend(supplement_notes(note_doc,sha))
            unscoped_rows.extend(_word_candidates(note_doc,sha))
        source_rows.extend(_fact(r) for r in records)
        receipts[sha] = {"role":entry["role"], "located_records":len(records)}
    context = build_numeric_context(source_rows, formulas=formulas)
    context["material_receipts"] = receipts
    context["unscoped_rows"] = unscoped_rows
    oldpath = historical_docx or next((m["path"] for m in materials if m.get("role") == "historical"), None)
    target = read_docx(target_docx)
    old = read_docx(oldpath) if oldpath else {}
    core = json.loads(Path(core_path).read_text(encoding="utf-8-sig")) if core_path else {}
    context["entities"] = draft_core.infer_entities(old, target, core.get("entities"))
    context["alignment_input"] = (old, target, target_cutoff)
    context["target_doc"] = _doc_index(target)
    context["target_glossary"] = target.get("glossary_terms", {})
    context["target_basis_declaration"] = _declared_financial_basis(target)
    output_model = read_docx(output_docx) if output_docx else {}
    context["output_doc"] = _doc_index(output_model) if output_model else {}
    context["output_glossary"] = output_model.get("glossary_terms", {})
    material_locations = {(r["material_sha256"],r["location"]):r for r in source_rows}
    registered_metrics = json.loads((ROOT/"scripts/eval/core/metric-set-core-27-v1.json").read_bytes())["metrics"] if core else []
    period_kinds = {m["key"]:m["period_kind"] for m in registered_metrics}
    for metric in core.get("metrics", []):
        if metric.get("verification_status") != "verified":
            continue
        metric = dict(metric, period_kind=period_kinds.get(metric["key"],metric.get("period_kind")))
        components = metric.get("components") or {}
        registered = {"source":metric["source"]} if metric.get("source") else components
        checked = {}
        for role, record in registered.items():
            current = material_locations.get((record.get("material_sha256"),record.get("locator")))
            if (not current or not _identical(_fact(record), current) or current["label"] != record.get("label")
                    or _convert(current["value"], current["unit"], record.get("unit")) != Decimal(str(record["value"]))):
                break
            checked[role] = current
        if not checked or len(checked) != len(registered):
            continue
        for position in metric.get("positions", []):
            value = position.get("gold_number") or {}
            site = _site(position.get("locator"))
            if not site or value.get("value") is None:
                continue
            context["positions"].setdefault(site, []).append((position, metric, checked))
    return context


def _compute_rule(rule, target, context):
    operands, records = [], []
    op = rule["op"]
    for operand in rule.get("inputs", []):
        if any(operand.get(k) and operand[k] != target.get(k) for k in ("subject", "basis")):
            return None
        if operand.get("period") and _period(operand["period"]) != _period(target.get("period")) and op not in {"difference", "growth"}:
            return None
        identity = dict(target, **operand)
        candidates = [s for s in context["buckets"].get(_labelled(context,identity["label"]), ())
                      if _identical(identity, s)]
        unit = "CNY" if op in ("share", "growth") and any(_unit(c["unit"]) in sources.MONEY for c in candidates) else identity["unit"]
        normalized = [_convert(c["value"], c["unit"], unit) for c in candidates]
        if len(set(normalized)) != 1 or normalized[0] is None:
            return None
        operands.append(normalized[0])
        records.append(_ref(candidates[0]))
    with localcontext() as precision:
        precision.prec = 100
        if op == "sum" and len(operands)>=2:
            value = sum(operands)
        elif op == "difference" and len(operands)==2:
            value = operands[0] - operands[1]
        elif op in ("share", "growth") and len(operands)==2 and operands[1] and _unit(target.get("unit"))=="PERCENT":
            value = (operands[0] if op=="share" else operands[0]-operands[1]) / operands[1] * 100
        else:
            return None
    return value, {"formula":op, "inputs":records, "result":str(value), "unit":target["unit"],
                   **({"definition":rule["definition"]} if rule.get("definition") else {})}


def _core_value(position, metric, checked, target):
    if "source" in checked:
        raw = checked["source"]
        return _convert(raw["value"], raw["unit"], target["unit"]), "A1", {"sources":[_ref(raw)]}
    parts = {k.rsplit(".",1)[-1]:draft_core.amount(v) for k,v in checked.items()}
    fd = metric["formula"]
    allowed = set(parts) | {"ebitda"}
    try:
        subtree = fd.get("ebitda_definition")
        if subtree and "ebitda" not in parts:
            node, used = draft_core.parse_formula(subtree["expr"],allowed)
            if not set(used).issubset(parts):
                return None
            parts["ebitda"] = draft_core.evaluate(node, parts)
        pct = _unit(metric["expected"]["unit"])=="PERCENT"
        node, used = draft_core.parse_formula(fd["source_expression"],allowed,percentage=pct)
        if not set(used).issubset(parts):
            return None
        raw = draft_core.evaluate(node,parts) * (100 if pct else 1)
        unit = metric["expected"]["unit"] if pct or metric["expected"]["unit"]=="TIMES" else "CNY"
        with localcontext() as precision:
            precision.prec = 650
            exact = Decimal(raw.numerator) / Decimal(raw.denominator)
            value = _convert(exact,unit,target["unit"])
    except (ValueError, KeyError, InvalidOperation, ZeroDivisionError):
        return None
    return value, "A2", {"formula":fd["expr"], "inputs":{k:_ref(v) for k,v in checked.items()},
                        "result":str(raw), "unit":unit}


def _shown(value, target):
    places = target.get("decimal_places")
    if places is None:
        places = max(0, -Decimal(sources.number(target["value"])).as_tuple().exponent)
    if type(places) is not int or not 0 <= places <= 100:
        return None
    with localcontext() as calc:
        calc.prec = 650
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _core_period_matches(anchored, metric, inputs):
    period = dict(_period(anchored))
    if not period.get("end") or period.get("start", period["end"]) > period["end"]:
        return False
    kind = metric.get("period_kind") or ("flow" if "start" in period else "stock")
    if kind not in {"flow","stock"} or (kind == "flow" and "start" not in period):
        return False
    # A registered stock metric uses the closing balance even under a reporting-period heading.
    required = period if kind == "flow" else {"end":period["end"]}
    statements = {"balance_sheet":"stock", "income_statement":"flow", "cash_flow":"flow"}
    return all(dict(_period(s.get("period"))) == required
               and statements.get(s.get("for_statement") or s.get("statement"),kind) == kind
               for s in inputs.values())


def _assess(target, context, core_records=()):
    base = {"target":_ref(target), "searched_materials":context["material_receipts"]}
    def result(tag, reason, **detail):
        return {"class":tag, "evidence":dict(base, reason=reason, **detail)}
    fields = {"amount":sources.number(target.get("value")) is not None, "unit":target.get("unit"),
              "account":_labelled(context,target.get("label")), "period":_period(target.get("period")),
              "subject":sources.compact(target.get("subject")), "basis":target.get("basis")}
    missing = [field for field, known in fields.items() if not known]
    if target.get("qualifier"):
        missing.append("qualifier")
    if "amount" in missing or "unit" in missing:
        return result("A5-身份", "target_amount_or_unit_unavailable", missing_identity=missing,
                      read_reason=target.get("read_reason", "no_located_target_amount_or_unit"))
    label = _labelled(context, target.get("label"))
    for position, metric, checked in core_records:
        checks = position["anchor"]
        oldlabel = checks.get("row_label") or checks.get("metric_label")
        if not label or label != _labelled(context,oldlabel):
            continue
        anchored = (checks.get("column") or {}).get("period") or checks.get("period")
        if (not _period(anchored) or target.get("period") and _period(anchored) != _period(target["period"])
                or len(core_records) != 1 or target.get("qualifier") or not checked):
            continue
        owners = {(c.get("subject"),c.get("basis")) for c in checked.values()}
        if len(owners) != 1:
            continue
        owner, basis = next(iter(owners))
        if (not owner or not basis or position.get("metric_scope", basis) != basis
                or target.get("basis") and target["basis"] != basis
                or target.get("subject") and sources.compact(target["subject"]) != sources.compact(owner)):
            continue
        # A registered frozen position fixes missing identity components only at its exact slot.
        if not _core_period_matches(anchored,metric,checked):
            continue
        quantity = _core_value(position, metric, checked, target)
        if quantity and quantity[0] is not None:
            value, tag, details = quantity
            identity = dict(target, subject=owner, basis=basis, period=anchored)
            return result(tag if _display_equal(value,target) else "A4","verified_metric_position",
                          target=_ref(identity), metric_key=metric["key"], pos_id=position["pos_id"], **details)
    candidates = context["buckets"].get(label, ())
    rules = context["formulas"].get(label, ())
    if missing == ["basis"]:
        by_basis = defaultdict(list)
        for record in candidates:
            basis = record.get("basis")
            if basis and _identical(dict(target, basis=basis), record):
                value = _convert(record["value"],record.get("unit"),target["unit"])
                if value is not None:
                    by_basis[basis].append((record, value))
        supported = [(record,v) for entries in by_basis.values() for record,v in entries]
        if len(by_basis) > 1 and len({_shown(v, target) for _,v in supported}) > 1:
            return result("A5", "multiple_materially_supported_bases",
                          candidates=[_ref(c) for c,_ in supported])
    if missing:
        if not target.get("qualifier"):
            _, equivalent = _partial_row_evidence(target, context)
            if equivalent:
                return result("A1-候选", "partial_account_same_row_value_identity_unresolved",
                              missing_identity=missing, candidates=equivalent)
        return result("A5-身份", "unresolved_disclosure_identity", missing_identity=missing,
                      qualifier=target.get("qualifier"), candidate_count=len(candidates),
                      candidate_locations=[_ref(c) for c in candidates])

    same = [c for c in candidates if _identical(target,c)]
    comparable = [(c,_convert(c["value"],c["unit"],target["unit"])) for c in same]
    comparable = [(c,v) for c,v in comparable if v is not None]
    if comparable:
        hits = [_display_equal(v,target) for c,v in comparable]
        with localcontext() as calc:
            calc.prec = 650
            places = target.get("decimal_places")
            if places is None:
                places = max(0,-Decimal(sources.number(target["value"])).as_tuple().exponent)
            if type(places) is not int or not 0 <= places <= 100:
                return result("A3", "display_precision_unavailable")
            values = {v.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) for c,v in comparable}
        tag = "A5" if len(values)>1 else "A1" if all(hits) else "A4"
        refs = [_ref(c) for c,v in comparable]
        if tag == "A5":
            return result(tag, "dated_scoped_material", candidates=refs)
        return result(tag, "dated_scoped_material", sources=refs)
    for rule in rules:
        calc = _compute_rule(rule,target,context)
        if calc:
            value, detail = calc
            return result("A2" if _display_equal(value,target) else "A4","identity_bound_formula", **detail)
    lexical, equivalent = _partial_row_evidence(target,context)
    if equivalent:
        return result("A1-候选","partial_account_same_row_value_identity_unresolved", candidates=equivalent,
                      lexical_candidate_count=len(lexical))
    return result("A3", "no_comparable_dated_source_or_formula" if candidates or rules else "no_located_account_or_explicit_formula",
                  other_identity_count=len(candidates), lexical_candidate_count=len(lexical), lexical_candidates=lexical)


def _recover_target(frozen_item, context):
    """Regenerate the freezer's occurrence IDs to resolve unlabelled frozen locators."""
    if not context.get("alignment_input"):
        return {}
    if "aligned_items" not in context:
        from scripts.eval.scorers.update import align, disclosure, text_review
        from scripts.eval.expect import build_expected as expected
        old, target, cutoff = context["alignment_input"]
        periods = {"stock":cutoff, "flow":{"start":cutoff[:4]+"-01-01", "end":cutoff}}
        metrics = json.loads((ROOT/"scripts/eval/core/metric-set-core-27-v1.json").read_text(encoding="utf-8"))
        comp = align.compare_documents(old,target,target=periods,glossary_terms=target["glossary_terms"],metrics=metrics["metrics"])
        obs = comp["observations"]
        if "text_blocks" in comp:
            obs = text_review.mechanical_rows(obs,disclosure.unverified_tenure_slots(comp))
        occurrences = Counter()
        index = {}
        for record in obs:
            if record["dimension"] != "number":
                continue
            rule = expected.expected_action(record["kind"],record["actual"],True)
            if not rule:
                continue
            anchor = expected.present(record["anchor"])
            item_id = expected.item_id("number",record["kind"],rule[0],anchor,occurrences)
            new = record.get("new") or {}
            index[item_id] = dict(new,gold_locator=record.get("new_locator"),source_anchor=anchor)
        context["aligned_items"] = index
    return context["aligned_items"].get(frozen_item.get("id"), {})


def numeric_row(draft_row, frozen_item, context):
    if not draft_row.get("gold_locator") and not draft_row.get("location") and frozen_item.get("id"):
        restored = _recover_target(frozen_item,context)
        if restored:
            draft_row = {**draft_row, **restored}
    if "location" in draft_row and "label" in draft_row:
        target = draft_row
    else:
        target = _native_context(draft_row, frozen_item, context, "target")
    records = context["positions"].get(_site(draft_row.get("gold_locator")), ())
    if (len(records) == 1 and not target.get("unit") and target.get("value") is not None
            and target.get("read_reason") != "conflicting_printed_table_units"):
        pos, _, _ = records[0]
        frozen_number = pos.get("gold_number") or {}
        unit = frozen_number.get("unit")
        if (unit and _display_equal(_convert(frozen_number.get("value"),unit,unit),target)
                and frozen_number.get("decimal_places") == target.get("decimal_places")):
            target["unit"] = unit
            target.setdefault("identity_evidence", {})["unit_from_verified_position"] = pos["pos_id"]
    result = _assess(target, context, records)
    if draft_row.get("arithmetic_join"):
        result["evidence"]["unbound_arithmetic_candidates"] = draft_row["arithmetic_join"].get("total",0)
    return result


def _output_vocabulary(context):
    if "output_vocabulary" not in context:
        labels = set(context["aliases"])
        for records in context["buckets"].values():
            for record in records:
                labels.update((_canon_label(record["label"]), sources.account(record["label"])))
        labels.update(rule["label"] for rules in context["formulas"].values() for rule in rules)
        for positions in context["positions"].values():
            for pos, _, _ in positions:
                anchor = pos["anchor"]
                labels.add(anchor.get("row_label") or anchor.get("metric_label") or "")
        context["output_vocabulary"] = {name for name in labels if len(name)>1}
    return context["output_vocabulary"]


def _read_narrative_identity(target, block, context, side="output", anchor_label=None):
    from scripts.eval.scorers.update import align, disclosure, periods
    loc = target["location"]
    text = block["text"]
    sentence_at = next(((i,s) for i,end,s in align._sentences(text) if i<=loc["start"] and loc["end"]<=end),None)
    if not sentence_at:
        return
    offset, sentence = sentence_at
    start, end = loc["start"]-offset, loc["end"]-offset
    glossary = context.get(side + "_glossary", {})
    compact = sources.compact(sentence)
    names = {name:{} for name in _output_vocabulary(context) if name in compact}
    if anchor_label and len(anchor_label)>1 and anchor_label in compact:
        names[anchor_label] = {}
    bound = next((t for t in align._narrative_tokens(sentence,glossary,names,core_accounts=True)
                  if (t["start"],t["end"])==(start,end)),None)
    mentions = align._narrative_mentions(sentence,names,core_accounts=True)
    mention = next((m for m in mentions if bound and m[0]==bound.get("mention_start")),None)
    dates = periods.scan_periods(sentence,glossary_terms=glossary)
    tenure = disclosure.tenure_date_spans(sentence) if dates else set()
    dates = [d for d in dates if (d["start"],d["end"]) not in tenure]
    values = [n for n in numbers.scan_numbers(sentence,context="narrative")
              if n["status"] in {"value","marker","unsupported"} and not any(d["start"]<n["end"] and n["start"]<d["end"] for d in dates)]
    series = align._series_bindings(sentence,values,dates,mentions,core_accounts=True)
    if start in series:
        when = series[start][0]
    else:
        # Distinct dates can govern distinct clauses but a comma-separated
        # date list cannot select one endpoint without a corresponding value list.
        left = max((i+1 for i,c in enumerate(sentence[:start]) if c in "，,；;"),default=0)
        right = next((i for i in range(end,len(sentence)) if sentence[i] in "，,；;"),len(sentence))
        local_dates = [d for d in dates if left<=d["start"] and d["end"]<=right]
        when = None
        if len(dates)==1 and (dates[0]["end"]<=start or local_dates):
            when = dates[0].get("period")
        elif len(local_dates)==1 and mention and left<=mention[0]:
            date = local_dates[0]
            is_list_member = any(
                (first is date or second is date)
                and align._LIST_SEPARATOR.fullmatch(sentence[first["end"]:second["start"]])
                for first,second in zip(dates,dates[1:]))
            if not is_list_member:
                when = date.get("period")
    target["period"] = when
    label = bound["label"] if bound and bound.get("label") and mention else ""
    if label:
        target["label"] = label
        prefix_qualifier = re.search(r"(?:其他|受限|非流动|其中的|境外|少数股东)[的\s]*$",sentence[:mention[0]])
        bridge = sentence[mention[1]:start]
        suffix_qualifier = re.match(r"\s*(?:的)?(?:账面净额|账面余额|账面价值|减值准备|坏账准备|公允价值|"
                                    r"融资租赁|租赁|抵押|质押|受限|不含|剔除)",bridge)
        delta = re.search(r"(?:较|比|环比|同比)[^，,；;。]{0,20}?"
                          r"(?:增加|增多|增长|上升|减少|下降|降低)(?!至|到|为)", bridge)
        for restriction in (prefix_qualifier, suffix_qualifier, delta):
            if restriction:
                target["qualifier"] = restriction[0].strip()
                break
        # A value after an explicit deduction belongs to the resulting amount.
        # The nearest recognized account may be the last subtracted operand.
        left = max((i+1 for i,c in enumerate(sentence[:start]) if c in "，,；;"), default=0)
        deduction = re.search(r"(?:扣除|剔除|扣减)([^，,；;。]+?)[以之]?后(?:的)?"
                              r"([^，,；;。]+?)(?:合计为|合计|为|是|达|约为)$", sentence[left:start])
        if deduction:
            label = deduction[2].strip()
            target.update(label=label, qualifier=deduction[0].strip())
        actual_scope = align._narrative_scope(sentence,mention,start)
        if deduction and not actual_scope:
            prefix = sentence[:start]
            declared = re.search(r"(?:^|[，,；;])\s*(?:公司|发行人|本公司)(合并|母公司|公司本部)"
                                 r"(?:财务)?(?:报表)?口径(?:下|内)", prefix)
            if (declared and len(set(re.findall(r"合并|母公司|公司本部|单体|个别", prefix))) == 1
                    and not re.search(r"子公司|担保人|标的公司|交易对手", prefix[declared.end():])):
                actual_scope = sources.scope_of(declared[1])
        if actual_scope != "ambiguous":
            target["basis"] = actual_scope or _scope(reversed(block.get("section",[])))
    entities = context["entities"]
    prefix = sentence[:start]
    owner = draft_core.disclosure_owner.attribute(prefix,label,entities,draft_core.FINANCIAL_SUBJECTS,None,loc)
    roles = {n for n in (entities.get("issuer"),*entities.get("issuer_aliases",()),"发行人","本公司") if n}
    issuer = owner.get("status")=="issuer" if owner else draft_core.financial_owner(prefix,roles,label)
    position = {"kind":"narrative_number","anchor":{"metric_label":label,"section":block.get("section",[]),"quote_hint":sentence},
                "number":{"start":start,"end":end},"issuer_attribution":owner or {}}
    if issuer and draft_core.issuer_disclosure(position,entities,target["basis"]):
        target["subject"] = entities.get("issuer")


def _output_identity(locator, physical, context):
    # No frozen anchor, target-side locator or scorecard account enters this reader.
    target = _native_context(dict(physical, output_locator=locator),{},context,"output")
    site = _site(locator)
    if "table" in locator:
        table, row, column, _ = context["output_doc"][site]
        from scripts.eval.scorers.update.periods import scan_periods
        literal = scan_periods(column.get("header",""),glossary_terms=context.get("output_glossary",{}))
        options = column.get("periods") or ([column["period"]] if column.get("period") else [])
        if len({_period(d.get("period")) for d in literal})>1 or len({_period(p) for p in options})!=1:
            target["period"] = None
    else:
        target.update(label=None,period=None,basis=None,subject=None)
        _read_narrative_identity(target,context["output_doc"][site[:2]],context)
    target["physical_period_bound"] = bool(_period(target.get("period")))
    return target


def _physical_amount(locator, context, side="output"):
    site = _site(locator)
    if not site:
        return None
    if "table" in locator:
        node = context[side + "_doc"].get(site)
        if not node:
            return None
        table, row, column, title = node
        cell = next((c for c in row["cells"] if _site(c.get("locator")) == site), None)
        if not cell:
            return None
        printed = numeric_table.printed_units(row,column)
        unit = numeric_table.unit(table,row,column,cell,title,printed=printed)
        if len(printed) > 1:
            parsed = numbers.parse_number(cell["text"],context="cell")
            value = str(parsed["value"]) if parsed["status"] == "value" else None
            return {"value":value, "unit":None, "decimal_places":parsed.get("decimal_places"),
                    "read_reason":"conflicting_printed_table_units",
                    "identity_evidence":{"conflicting_printed_units":sorted(printed)}}
        if cell["text"].strip() in numbers.CELL_ZERO_SYMBOLS and _unit(unit) not in sources.MONEY:
            return None
        parsed = numbers.parse_number(cell["text"],context="cell",unit=unit)
        if parsed.get("status") == "value" and not parsed.get("unit") and unit in numeric_table.OTHER_UNITS:
            parsed = dict(parsed, unit=unit)
    else:
        paragraph = context[side + "_doc"].get(site[:2])
        if not paragraph:
            return None
        tokens = numbers.scan_numbers(paragraph["text"],context="narrative")
        parsed = next((t for t in tokens if (t["start"],t["end"]) == site[2:]), {})
    if parsed.get("status") != "value":
        return None
    return {"value":str(parsed["value"]), "unit":parsed.get("unit"), "decimal_places":parsed["decimal_places"]}


def _unassessed(reason, **detail):
    return {"class":"unassessed", "needs_review":True, "evidence":{"reason":reason, **detail}}


def _document_period(target, context, side):
    if side == "output":
        return target.get("physical_period_bound", False)
    locator = target.get("location") or {}
    site = _site(locator)
    if not site:
        return False
    if "table" in locator:
        node = context[side + "_doc"].get(site)
        if not node:
            return False
        column = node[2]
        periods = column.get("periods") or [column.get("period")]
    else:
        from scripts.eval.scorers.update.periods import scan_periods
        block = context[side + "_doc"].get(site[:2]) or {}
        # A period elsewhere in a different sentence cannot qualify this disclosure.
        text = block.get("text", "")
        prefix = re.split("[。；;！？!?]", text[:locator["start"]])[-1]
        periods = [p.get("period") for p in scan_periods(prefix)]
        if len({_period(p) for p in periods if p}) != 1:
            return False
    return bool(_period(target.get("period"))) and _period(target["period"]) in [_period(p) for p in periods]


def _same_metric(before, after, context):
    label = _labelled(context,before.get("label"))
    return (bool(label and before.get("subject"))
            and label == _labelled(context,after.get("label"))
            and sources.compact(before["subject"]) == sources.compact(after.get("subject"))
            and _period(before.get("period")) == _period(after.get("period"))
            and _convert("1",before.get("unit"),after.get("unit")) is not None
            and not (before.get("qualifier") or after.get("qualifier"))
            and _document_period(before,context,"target") and _document_period(after,context,"output"))


def _basis_witnesses(target, context):
    records = context["buckets"].get(_labelled(context,target["label"]), ())
    by_basis = defaultdict(list)
    for source in records:
        basis = source.get("basis")
        if not basis or (target.get("basis") and target["basis"]!=basis):
            continue
        if not source.get("location") or not source.get("material_sha256") or not _identical(dict(target,basis=basis),source):
            continue
        value = _convert(source["value"],source.get("unit"),target["unit"])
        if value is not None:
            by_basis[basis].append((source,value))
    # Conflicting values within one scope cannot authenticate that interpretation.
    return {basis:{"basis":basis,"reported":_ref(target),"sources":[_ref(s) for s,v in rows]}
            for basis,rows in by_basis.items() if all(_display_equal(v,target) for s,v in rows)}


def _frozen_output_records(before, after, records):
    basis = after.get("basis")
    if not basis or basis != before.get("basis"):
        return ()
    compatible = []
    for pos, metric, inputs in records:
        if not metric.get("formula") or pos.get("metric_scope") != basis:
            continue
        checked = all(s.get("material_sha256") and s.get("location") and s.get("basis")==basis
                      and sources.compact(s.get("subject"))==sources.compact(after["subject"])
                      for s in inputs.values())
        if inputs and checked and _core_period_matches(after["period"],metric,inputs):
            compatible.append((pos,metric,inputs))
    return compatible


def numeric_output(output_row, frozen_item, context):
    observation = output_row.get("observation") or {}
    if output_row.get("deleted") and output_row.get("required_financial"):
        old = output_row.get("old_locator") or observation.get("old_locator")
        deletion = {"old_locator":old, "new_locator":output_row.get("output_locator"),"deletion_observation":observation,
                    "target_location":output_row.get("location") or (output_row.get("target_row") or {}).get("gold_locator")}
        if (not isinstance(old,dict) or not old.get("part") or not any(type(old.get(k)) is int for k in ("table","paragraph"))
                or observation.get("actual") not in {"removed","deleted"} or output_row.get("physical_observation") is False):
            return _unassessed("required_deletion_lacks_physical_observation", **deletion)
        return {"class":"B4", "evidence":dict(deletion,reason="required_financial_disclosure_deleted")}
    locator = output_row.get("output_locator")
    observed = {k:output_row.get(k) for k in ("value","unit","decimal_places")}
    physical = _physical_amount(locator, context)
    if not physical or not physical.get("unit"):
        return _unassessed("output_location_or_amount_unresolved",output_locator=locator,observed=observed,physical=physical)
    if (_unit(observed["unit"]) != physical["unit"] or sources.number(observed["value"]) is None
            or Decimal(sources.number(observed["value"])) != Decimal(physical["value"])
            or (observed["decimal_places"] is not None and observed["decimal_places"] != physical["decimal_places"])):
        return _unassessed("output_observation_mismatch",output_locator=locator,observed=observed,physical=physical)
    actual = _output_identity(locator,physical,context)
    if not actual.get("label") or not actual.get("period"):
        return _unassessed("output_account_or_period_unresolved",output_locator=locator,physical=physical,identity=_ref(actual))
    original = output_row.get("target_row") or {}
    if not original.get("gold_locator") and frozen_item.get("id"):
        original = _recover_target(frozen_item,context)
    gold_locator = original.get("gold_locator")
    target_read = _physical_amount(gold_locator,context,"target")
    records = ()
    if target_read and target_read.get("unit"):
        before = _native_context({**original,**target_read,"display_value":target_read["value"]},frozen_item,context,"target")
        if _same_metric(before, actual, context):
            if not _display_equal(_convert(before["value"],before["unit"],actual["unit"]),actual):
                first = _basis_witnesses(before,context)
                second = _basis_witnesses(actual,context)
                for target_basis, target_proof in first.items():
                    for output_basis, output_proof in second.items():
                        if target_basis != output_basis:
                            return {"class":"B5","evidence":{"reason":"two_materially_supported_bases",
                                    "target_basis":target_proof,"output_basis":output_proof}}
            records = _frozen_output_records(before,actual,context["positions"].get(_site(gold_locator), ()))
    assessed = _assess(actual,context,records)
    mapped = {"A1":"B1","A2":"B1","A3":"B3","A4":"B2"}
    if assessed["class"] not in mapped:
        return _unassessed("insufficient_evidence_for_basis_disagreement",assessment=assessed["evidence"],physical=physical)
    return {"class":mapped[assessed["class"]], "evidence":assessed["evidence"]}
