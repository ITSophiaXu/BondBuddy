"""Read the amount measure and unit from the printed grid of a disclosure table."""
import re
import unicodedata

from scripts.eval.scorers.update import numbers, periods


IDENTIFIER_COLUMNS = {"项目", "科目", "序号", "类别", "类型", "名称", "公司名称", "单位名称",
                      "单位", "款项性质", "公司", "业务类型", "指标", "项目名称", "会计科目", "分类"}
RATIO = re.compile(r"占比|比重|百分比|比例|占.{0,30}比重|毛利率|利润率|持股率|收益率|增长率|负债率|利率")
MONEY = re.compile(r"金额|余额|净额|原值|原价|摊销|价值|减值|坏账准备|资产|负债|收入|利润|支出|成本|费用|注册资本|实收资本|资金|税金|现金流|应收款|应付款|款项|发行规模|投资额|总投资|已投资|未来投资计划|销售额|EBITDA")
OTHER = re.compile(r"数量|期限|人数|日期|邮编|邮政编码")
DIMENSIONS = {"area": (r"面积", ("万平方米","平方米","㎡","平方公里")),
              "length": (r"长度|里程", ("公里","千米","米")),
              "weight": (r"重量|产量|销量|产能", ("万吨","吨")),
              "households": (r"户数|用户数", ("万户","户"))}
OTHER_UNITS = sorted({u for _,units in DIMENSIONS.values() for u in units},key=len,reverse=True)
UNIT_TOKEN = re.compile("|".join(OTHER_UNITS + ["亿元", "万元", "元", "%", "％", "倍"]))


def measure(text):
    text = unicodedata.normalize("NFKC", text or "").strip()
    if re.fullmatch(r"(?:流动|速动|现金)比率|(?:EBITDA)?利息保障倍数",text,re.I):
        return "times"
    if RATIO.search(text) or "%" in text:
        return "percent"
    for dimension,(pattern,_) in DIMENSIONS.items():
        if re.search(pattern,text):
            return dimension
    if OTHER.search(text):
        return "other"
    return "money" if MONEY.search(text) else None


def columns(table, glossary):
    """Expand actual header cell spans, including a measure row missed by the document model."""
    base = {c["index"]: dict(c) for c in table.get("columns", [])}
    by_col = {}
    grouped_measures = set()
    for i, row in enumerate(table.get("rows", [])[:4]):
        cells = [c for c in row.get("cells", []) if c.get("text", "").strip()]
        if not cells:
            break
        labels = [c["text"].strip() for c in cells]
        if not row.get("is_header"):
            if i == 0:
                header_labels = any(t in IDENTIFIER_COLUMNS or re.fullmatch(r"项目(?:单位|公司|开发企业|实施主体|位置)",t) for t in labels)
                named_measures = sum(bool(measure(t)) for t in labels)
                has_values = any(numbers.parse_number(t,context="cell").get("status") == "value" for t in labels)
                if len(cells) < 2 or has_values or not (header_labels or named_measures >= 2):
                    break
            elif (len(cells) >= 2 and all(c["col_start"] in grouped_measures for c in cells)
                  and all(periods.parse_period(t,glossary_terms=glossary) for t in labels)):
                pass  # Dedicated periods under a printed measure spanning these columns.
            elif (not any(measure(t) for t in labels)
                  or not all(measure(t) or t in IDENTIFIER_COLUMNS or periods.parse_period(t,glossary_terms=glossary)
                             for t in labels)
                  or any(len(t)>30 or re.search(r"\d", t) and not periods.parse_period(t,glossary_terms=glossary) for t in labels)):
                break
        for cell in cells:
            first = cell["col_start"]
            for idx in range(first, first+cell.get("col_span",1)):
                if cell.get("col_span",1) > 1 and measure(cell["text"]):
                    grouped_measures.add(idx)
                values = by_col.setdefault(idx, [])
                if cell["text"] not in values:
                    values.append(cell["text"])
    for idx, parts in by_col.items():
        col = base.setdefault(idx, {"index":idx})
        declared = list(col.get("header_parts") or ([col["header"]] if col.get("header") else []))
        for part in parts:
            if part not in declared:
                declared.append(part)
        col["header_parts"] = declared
        col["header"] = " / ".join(declared)
    return base


def printed_units(row, column):
    row_label = str(row.get("label") or "")
    header = str(column.get("header") or "")
    labels = [*re.findall(r"[（(]([^()（）]+)[）)]", row_label),
              *re.findall(r"[（(]([^()（）]+)[）)]", header)]
    if "%" in row_label or "％" in row_label:
        labels.append("%")
    # Financial units can also stand alone in a column heading.
    labels.extend(re.findall(r"亿元|万元|元|[%％]|倍", header))
    if header in numbers.UNIT_LABELS.values():
        labels.append(header)
    found = set()
    for label in labels:
        if label in numbers.UNIT_LABELS.values():
            found.add(label)
            continue
        found.update(numbers.UNIT_LABELS[token.replace("％","%")]
                     for token in re.findall(r"亿元|万元|元|[%％]|倍", label))
        # Nonfinancial measure names may appear in prose; require an actual unit annotation.
        dimension = re.fullmatch(r"\s*(?:单位\s*[:：]\s*)?(" + "|".join(OTHER_UNITS) + r")\s*", label)
        if dimension:
            token = dimension[1]
            found.add({"平方米":"㎡", "千米":"公里"}.get(token,token))
    return found


def unit(table, row, column, cell, title, *, printed=None):
    printed = printed_units(row,column) if printed is None else printed
    if printed:
        return next(iter(printed)) if len(printed) == 1 else None
    raw = row.get("label", "")
    caption = table.get("caption", "")
    unit_text = " ".join(v for v in (title, caption, table.get("title","")) if re.search(r"单位\s*[:：]", v or ""))
    declared = {numbers.unit_from_text(v) or v for v in UNIT_TOKEN.findall(unit_text)}
    if len(declared) > 1:
        labels = [*reversed(column.get("header_parts", [])), raw, row.get("measure_group","")]
        kind = next((measure(t) for t in labels if measure(t)), None)
        if kind == "times" and "TIMES" in declared:
            return "TIMES"
        if kind == "percent" and "PERCENT" in declared:
            return "PERCENT"
        if kind in DIMENSIONS:
            selected = declared.intersection(DIMENSIONS[kind][1])
            return selected.pop() if len(selected) == 1 else None
        money = {u for u in declared if u and u.startswith("CNY")}
        if kind == "money" and len(money) == 1:
            return money.pop()
        return None
    return (column.get("unit") or cell.get("unit") or table.get("unit")
            or (next(iter(declared)) if len(declared) == 1 else None))
