"""Build a case's private financial ruler from source material and document evidence."""

import argparse
import ast
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.eval.core import disclosure_owner
CATALOG = Path(__file__).with_name("metric-set-core-27-v1.json")
MONEY = {"CNY": 1, "CNY_10K": 10_000, "CNY_100M": 100_000_000}
UNITS = {**MONEY, "PERCENT": 1, "TIMES": 1}
ACCOUNTS = {
    "total_assets": ("balance_sheet", "资产总计", "资产总额", "资产合计", "总资产"),
    "total_liabilities": ("balance_sheet", "负债合计", "总负债", "负债总额", "负债总计"),
    "bonds_payable": ("balance_sheet", "应付债券"),
    "noncurrent_liabilities": ("balance_sheet", "非流动负债合计", "非流动负债总额", "非流动负债"),
    "current_assets": ("balance_sheet", "流动资产合计", "流动资产总额", "流动资产"),
    "current_liabilities": ("balance_sheet", "流动负债合计", "流动负债总额", "流动负债"),
    "inventory": ("balance_sheet", "存货", "存货净额"),
    "prepayments": ("balance_sheet", "预付款项", "预付账款", "预付款"),
    "other_current_assets": ("balance_sheet", "其他流动资产", "其它流动资产"),
    "operating_revenue": ("income_statement", "营业收入"),
    "total_operating_revenue": ("income_statement", "营业总收入"),
    "operating_cost": ("income_statement", "营业成本"),
    "total_profit": ("income_statement", "利润总额"),
    "ebitda": (None, "EBITDA", "息税折旧摊销前利润"),
    "interest_expense": (None, "计入财务费用的利息支出", "计入财务费用的利息费用", "费用化利息支出", "费用化利息"),
    "capitalized_interest": (None, "资本化利息", "资本化利息支出", "资本化的利息支出"),
    "depreciation": (None, "折旧", "固定资产折旧", "固定资产折旧、油气资产折耗、生产性生物资产折旧"),
    "amortization": (None, "摊销", "摊销费用"),
    "intangible_amortization": (None, "无形资产摊销"),
    "deferred_amortization": (None, "长期待摊费用摊销"),
}
EBITDA_DEFINITION = "利润总额+计入财务费用的利息支出+折旧+摊销"
# Absence requires a broader search than a positive account binding. An
# unfamiliar wording carrying the same accounting concept keeps the row open.
ABSENCE_HINTS = {
    "ebitda": ("息税折旧", "息税折摊", "税息折旧"),
    "interest_expense": ("利息", "借款费用"),
    "capitalized_interest": ("资本化", "资本化的借款费用", "利息资本化"),
    "depreciation": ("折旧", "折耗"),
    "amortization": ("摊销",),
}
FORMULA_OPERATORS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
FINANCIAL_ROLES = {"financial", "interimFinancial", "notes", "audit"}
PENDING = {"ppn": "【X】", "szse_private": "【X】", "other": "【待人工确认】"}
SHEETS = ("说明", "主体与期间", "指标", "位置", "公式")
DECISION_COLUMNS = ("决定", "修改", "备注")


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or "")))


def plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def canonical(value):
    return (json.dumps(plain(value), ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def private_path(home, ref):
    if not ref.startswith("private://"):
        raise ValueError("PRIVATE_REF_INVALID")
    parts = ref[10:].split("/")
    if any(not p or p in {".", ".."} or re.search(r'[\\%:\x00-\x1f?#]', p) for p in parts):
        raise ValueError("PRIVATE_REF_INVALID")
    root = Path(home).resolve()
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        raise ValueError("PRIVATE_REF_INVALID")
    return path


def registration_hash(descriptor, manifest):
    """Reconstruct the JS insertion order used to seal the immutable M1 descriptor."""
    snapshot = dict(descriptor, core_metrics=None, expected_changes=None, resolved_profile_id=None, profile_tier=None)
    snapshot["provenance"] = dict(snapshot["provenance"], added_at=None)
    def ordered(obj, keys):
        names = keys.split()
        return {k: obj[k] for k in [*names, *(k for k in obj if k not in names)] if k in obj}
    snapshot = ordered(snapshot, "version case_id family operation split resolved_profile_id profile_tier tags materials_manifest materials inputs pending_policy gold expected_changes core_metrics hard_gates scores reference_policy provenance")
    snapshot["tags"] = ordered(snapshot["tags"], "market offering relation source_format has_xlsx scanned_pdf_pages source_pages")
    snapshot["inputs"] = ordered(snapshot["inputs"], "target source_cutoff requirements_ref requirements_sha256")
    snapshot["inputs"]["target"] = ordered(snapshot["inputs"]["target"], "market offering reporting_cutoff")
    snapshot["materials"] = [ordered(m, "role sha256 bytes ext") for m in snapshot["materials"]]
    if snapshot.get("gold"):
        snapshot["gold"] = ordered(snapshot["gold"], "ref sha256 canary_ref")
    snapshot["provenance"] = ordered(snapshot["provenance"], "provided_by added_at authorization_ref")
    record = [snapshot, manifest["authorization_sha256"], [r["original_name"] for r in manifest["materials"]],
              (manifest.get("gold") or {}).get("original_name")]
    raw = json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def verify_registration(home, case, manifest, prefix):
    target = case["inputs"]["target"]
    source_tags, target_tags = manifest["source_tags"], manifest["target_tags"]
    if (manifest["version"] != "eval-private-intake-v1" or target["reporting_cutoff"] != manifest["cutoff"]["value"]
            or any(target[k] != target_tags[k] or case["tags"][k] != target_tags[k] for k in ("market", "offering"))
            or manifest["relation"] != case["tags"]["relation"]
            or registration_hash(case, manifest) != manifest["registration_sha256"]):
        raise ValueError("CORE_REGISTRATION_MISMATCH")
    base = "private://" + prefix + "cases/" + case["case_id"] + "/"
    if case["provenance"]["authorization_ref"] != base + "authorization.md" or case["inputs"]["requirements_ref"] != base + "requirements.txt":
        raise ValueError("CORE_REGISTRATION_MISMATCH")
    authorization = private_path(home, base + "authorization.md").read_bytes()
    if (hashlib.sha256(authorization).hexdigest() != manifest["authorization_sha256"]
            or case["inputs"]["requirements_sha256"] != manifest["requirements_sha256"]
            or file_hash(private_path(home, base + "requirements.txt")) != manifest["requirements_sha256"]):
        raise ValueError("CORE_REGISTRATION_MISMATCH")
    # M1 appended these two complete lines after the user's original authorization text.
    governance = authorization.decode("utf-8").splitlines()
    for label, tags in (("来源市场／发行方式：", source_tags), ("目标市场／发行方式：", target_tags)):
        lines = [line for line in governance if line.startswith(label)]
        if not lines or lines[-1] != label + tags["market"] + "/" + tags["offering"]:
            raise ValueError("CORE_REGISTRATION_MISMATCH")


def case_inputs(case, case_dir=None, home=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", case):
        raise ValueError("EVAL_ID_INVALID")
    directory = Path(case_dir or os.environ.get("BB_EVAL_CASES_DIR") or CATALOG.parent.parent / "cases/update")
    location = home or os.environ.get("BB_EVAL_HOME")
    if not location or not Path(location).is_absolute():
        raise ValueError("EVAL_HOME_REQUIRED")
    home = Path(location).resolve()
    descriptor = read_json(directory / (case + ".json"))
    prefix = "holdout/" if descriptor["split"] == "holdout" else ""
    if descriptor["materials_manifest"] != "private://" + prefix + "manifests/" + case + ".json":
        raise ValueError("EVAL_CASE_ID_MISMATCH")
    manifest = read_json(private_path(home, descriptor["materials_manifest"]))
    if any(obj["case_id"] != case for obj in (descriptor, manifest)) or manifest["split"] != descriptor["split"]:
        raise ValueError("EVAL_CASE_ID_MISMATCH")
    try:
        verify_registration(home, descriptor, manifest, prefix)
    except (KeyError, TypeError, UnicodeError):
        raise ValueError("CORE_REGISTRATION_MISMATCH") from None
    def fingerprints(records):
        return Counter((m["role"], m["sha256"], m["ext"], m["bytes"]) for m in records)
    if (fingerprints(descriptor["materials"]) != fingerprints(manifest["materials"])
            or len({m["sha256"] for m in manifest["materials"]}) != len(manifest["materials"])):
        raise ValueError("CORE_MATERIAL_CHANGED")
    materials = []
    for item in manifest["materials"]:
        if item["ref"] != "private://" + prefix + "materials/" + item["sha256"]:
            raise ValueError("CORE_MATERIAL_CHANGED")
        path = private_path(home, item["ref"])
        if path.stat().st_size != item["bytes"] or file_hash(path) != item["sha256"]:
            raise ValueError("CORE_MATERIAL_CHANGED")
        materials.append(dict(item, path=path, case_id=case, home=str(home)))
    gold = descriptor.get("gold")
    saved_gold = manifest.get("gold")
    if bool(gold) != bool(saved_gold) or (gold and (
        gold["ref"] != "private://" + prefix + "cases/" + case + "/gold/updated.docx"
        or saved_gold.get("ref") != gold["ref"] or saved_gold.get("sha256") != gold["sha256"]
    )):
        raise ValueError("CORE_MATERIAL_CHANGED")
    gold_path = private_path(home, gold["ref"]) if gold else None
    if gold and file_hash(gold_path) != gold["sha256"]:
        raise ValueError("CORE_MATERIAL_CHANGED")
    return home, descriptor, materials, gold_path


def metric_period(cutoff, metric):
    period = {"end": cutoff}
    if metric["period_kind"] == "flow":
        period["start"] = cutoff[:4] + "-01-01"
    return period


def round_exact(value, places):
    """Round half away from zero without relying on the Decimal context."""
    scaled = abs(Fraction(value)) * 10**places
    magnitude, remainder = divmod(scaled.numerator, scaled.denominator)
    if 2 * remainder >= scaled.denominator:
        magnitude += 1
    digits = str(magnitude).zfill(places + 1)
    if places:
        digits = digits[:-places] + "." + digits[-places:]
    return ("-" if value < 0 and magnitude else "") + digits


def amount(record):
    return Fraction(Decimal(str(record["value"]))) * UNITS[record["unit"]]


def parse_formula(expression, allowed, *, percentage=False):
    """Translate a fixed vocabulary and explicit arithmetic to a restricted AST."""
    text = compact(expression).translate(str.maketrans({"×": "*", "÷": "/", "−": "-", "–": "-", "—": "-"}))
    text = text.rstrip("。;；")
    text = re.sub(r"\*100%?$" if percentage else r"\*100%$", "", text)
    if {"operating_revenue", "operating_cost"} <= set(allowed):
        text = re.sub(r"营业毛利润|营业毛利额|营业毛利|毛利润|毛利额", "(营业收入-营业成本)", text)
    words = {compact(alias): key for key in allowed for alias in ACCOUNTS[key][1:]}
    lex = re.compile("|".join(map(re.escape, sorted(words, key=len, reverse=True))) + r"|[0-9]+(?:\.[0-9]+)?|[-+*/()]")
    fragments, offset = [], 0
    for token in lex.finditer(text):
        if token.start() != offset:
            raise ValueError("公式中有未识别的科目或运算")
        fragments.append(words.get(token[0], token[0]))
        offset = token.end()
    if not text or len(text) > 1600 or offset != len(text):
        raise ValueError("公式中有未识别的科目或运算")
    try:
        translated = " ".join(fragments)
        node = ast.parse(translated, mode="eval").body
    except (SyntaxError, RecursionError):
        raise ValueError("公式括号或运算顺序不完整") from None
    permitted = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Constant,
                 ast.UAdd, ast.USub, *FORMULA_OPERATORS)
    if any(not isinstance(n, permitted) for n in ast.walk(node)):
        raise ValueError("公式包含不支持的运算")
    for token in ast.walk(node):
        if isinstance(token, ast.Constant):
            token.decimal_text = ast.get_source_segment(translated, token)
            token.exact_value = Fraction(Decimal(token.decimal_text))
    keys = list(dict.fromkeys(t for t in fragments if t in allowed))
    if not keys:
        raise ValueError("公式没有可追溯的科目")
    return node, keys


class InvalidDenominator(ValueError):
    pass


class MissingComponents(ValueError):
    def __init__(self, reasons, proof_groups):
        super().__init__("；".join(reasons))
        self.proof_groups = proof_groups


def prove_missing(index, groups):
    probe = getattr(index, "absence_evidence", None)
    if not probe:
        return None
    for group in groups:
        evidence = {}
        for key in group:
            result = probe((*ACCOUNTS[key][1:], *ABSENCE_HINTS.get(key, ())))
            if not result:
                break
            evidence[key] = result
        else:
            return evidence
    return None


def evaluate(node, values):
    if isinstance(node, ast.Name):
        return values[node.id]
    if isinstance(node, ast.Constant):
        return node.exact_value
    if isinstance(node, ast.UnaryOp):
        value = evaluate(node.operand, values)
        return -value if isinstance(node.op, ast.USub) else value
    left = evaluate(node.left, values)
    right = evaluate(node.right, values)
    if isinstance(node.op, ast.Add):
        return left + right
    if isinstance(node.op, ast.Sub):
        return left - right
    if isinstance(node.op, ast.Mult):
        return left * right
    if right <= 0:
        raise InvalidDenominator("按原始分项计算的分母为零或负数")
    return left / right


def rendered_formula(node, scope):
    if isinstance(node, ast.Name):
        return scope + "." + node.id
    if isinstance(node, ast.Constant):
        return node.decimal_text
    if isinstance(node, ast.UnaryOp):
        return ("-" if isinstance(node.op, ast.USub) else "+") + rendered_formula(node.operand, scope)
    return "(" + rendered_formula(node.left, scope) + " " + FORMULA_OPERATORS[type(node.op)] + " " + rendered_formula(node.right, scope) + ")"


def formula_notes(doc, labels):
    labels = {compact(label) for label in labels}
    rows = []
    for row in doc.get("formula_notes", []):
        if compact(row["label"]) in labels:
            rows.append((row["expression"], row["text"]))
    # source_outline recognizes numbered notes; also retain unnumbered/unsupported notes.
    # An unrecognized historical expression must never silently select the default.
    for p in doc.get("paragraphs", []):
        for fragment in re.split(r"[；;\n]", p.get("text", "")):
            text = compact(fragment)
            found = re.fullmatch(r"(?:注[:：]?)?(?:(?:\(\d+\)|\d+[.、:]))?(.{1,35}?)=(.+)", text)
            if found and found[1].rstrip(":") in labels:
                rows.append((found[2], fragment.strip()))
    return list({compact(expr): (expr, note) for expr, note in rows}.values())


def legal_name(value):
    text = re.sub(r"^(?:编制单位|编报单位|单位名称|编制企业)[:：]?", "", compact(value))
    match = re.fullmatch(r"([\u3400-\u9fffA-Za-z0-9·()]{2,75}(?:有限公司|有限责任公司|集团公司))[。]?", text)
    return match[1] if match else None


def find_source(index, scope, label, aliases, statement, entity_names=()):
    records = index.lookup(scope, label, aliases=aliases, statement=statement)
    candidates = sorted((plain(c) for c in records if c.get("value") is not None
                         and c.get("unit") in MONEY), key=lambda c: (c["material_sha256"], c["locator"]))
    if not candidates:
        return None, [], "未在本期财务材料中定位有单位、期间和口径的科目"
    entities = {legal_name(name) for name in entity_names} - {None}
    if entities:
        issuer_records = [r for r in candidates if not legal_name(r.get("entity")) or legal_name(r["entity"]) in entities]
        if not issuer_records:
            return None, candidates, "财务材料中该行的编制主体与本案发行人不符"
        candidates = issuer_records
    if len({amount(c) for c in candidates}) != 1:
        return None, candidates, "同一口径和期间的财务材料候选值冲突"
    if any(check.get("cny_cent_equal") is False for source in candidates
           for check in source.get("verification", {}).get("independent_checks", [])):
        return None, candidates, "原件权益期末合计与同期间、同主体的独立勾稽结果冲突"
    return candidates[0], candidates, ""


def infer_entities(old, gold, manifest_entities=None):
    """Read explicit glossary definitions, issuer identity and disclosed relationships."""
    data = {"issuer": "", "issuer_aliases": [], "related_allowed": [], "foreign_entities": []}
    if manifest_entities:
        for key in data:
            if manifest_entities.get(key):
                data[key] = manifest_entities[key] if key == "issuer" else list(manifest_entities[key])
    for doc in (gold or {}, old):
        glossary = dict(doc.get("glossary_terms", {}))
        for table in doc.get("tables", []):
            for row in table.get("rows", []):
                cells = [c.get("text", "").strip() for c in row.get("cells", [])]
                if 2 <= len(cells) <= 4 and cells[0] and cells[-1]:
                    glossary.setdefault(cells[0], cells[-1])
        for raw_key, definition in glossary.items():
            if not isinstance(definition, str):
                continue
            keys = [k.strip() for k in re.split(r"[、，,/或]", compact(raw_key)) if k.strip()]
            if any(k in {"发行人", "本公司", "公司", "公司全称", "发行人全称"} for k in keys):
                name = re.fullmatch(r"(?:指|系指)?([\u3400-\u9fffA-Za-z0-9（）()·]{2,65}?(?:股份有限公司|有限责任公司|有限公司|集团公司))[。；;]?", compact(definition))
                if name:
                    data["issuer"] = data["issuer"] or name[1]
                    if name[1] == data["issuer"]:
                        data["issuer_aliases"].extend(k for k in keys if k != name[1])
            if any(re.fullmatch(r"(?:担保人|担保方|发行人控股股东|实际控制人|母公司|子公司)", k) for k in keys):
                related = re.fullmatch(r"(?:指)?([\u3400-\u9fffA-Za-z0-9（）()·]{2,65}(?:有限公司|集团公司))[。]?", compact(definition))
                if related:
                    data["related_allowed"].append(related[1])
        if not data["issuer"]:
            for p in doc.get("paragraphs", [])[:35]:
                m = re.fullmatch(r"(?:发行人(?:名称)?[:：]?)?([\u3400-\u9fffA-Za-z0-9（）()·]{2,55}?(?:股份有限公司|有限责任公司|有限公司|集团公司))(?:募集说明书.*)?", compact(p.get("text", "")))
                if m:
                    data["issuer"] = m[1]
                    break
    for key in ("issuer_aliases", "related_allowed", "foreign_entities"):
        data[key] = list(dict.fromkeys(v for v in data[key] if v and v != data["issuer"]))
    allowed = {compact(v).casefold() for v in [data["issuer"], *data["issuer_aliases"], *data["related_allowed"]]}
    data["foreign_entities"] = [v for v in data["foreign_entities"] if compact(v).casefold() not in allowed]
    return data


def entity_evidence(home, case, materials):
    prefix = "holdout/" if case["split"] == "holdout" else ""
    directory = "private://" + prefix + "source-evidence/" + case["case_id"]
    versions = [(1, "entities.json")]
    for candidate in private_path(home, directory).glob("entities-v*.json"):
        match = re.fullmatch(r"entities-v([1-9][0-9]*)\.json", candidate.name)
        if match and int(match[1]) >= 2:
            versions.append((int(match[1]), candidate.name))
    ref = directory + "/" + max(versions)[1]
    path = private_path(home, ref)
    if not path.exists():
        return {}, {"status": "unavailable", "reason": "缺少与本案原稿及标准稿指纹绑定的外部主体名单"}
    data = path.read_bytes()
    try:
        record = json.loads(data)
        historical = next(m["sha256"] for m in materials if m["role"] == "historical")
        if not (record["version"] == "eval-entity-evidence-v1" and record["case_id"] == case["case_id"]
                and record["historical_sha256"] == historical and record["gold_sha256"] == (case.get("gold") or {}).get("sha256")
                and isinstance(record["issuer"], str) and record["issuer"].strip()):
            raise ValueError
        for key in ("issuer_aliases", "related_allowed", "foreign_entities"):
            if not isinstance(record[key], list) or not all(isinstance(v, str) and v.strip() for v in record[key]):
                raise ValueError
    except (ValueError, KeyError, TypeError, StopIteration):
        raise ValueError("CORE_ENTITY_EVIDENCE_INVALID") from None
    return record, {"status": "verified", "ref": ref, "sha256": hashlib.sha256(data).hexdigest()}


def document_terms(doc):
    return {str(k): v for k, v in doc.get("glossary_terms", {}).items() if isinstance(v, str) and v}


def metric_labels(metric):
    return [metric["label"], *metric["aliases"]]


def usable_number(number):
    return number.get("value") is not None and number.get("unit") in UNITS and number.get("status", "value") == "value"


def mentioned(doc, metric):
    labels = [compact(v) for v in metric_labels(metric)]
    for table in doc.get("tables", []):
        for row in table.get("rows", []):
            label = compact(row.get("label", ""))
            if any(v in label for v in labels):
                return True
    return any(any(v in compact(p.get("text")) for v in labels) for p in doc.get("paragraphs", []))


def historical_signature(p):
    a = p["anchor"]
    return (p["kind"], tuple(a.get("section", [])), a.get("story"), a.get("table_ordinal"),
            compact(a.get("row_label")), a.get("old_paragraph"), a.get("sentence_ordinal"))


def pro_forma_context(text):
    value = compact(text)
    if not value:
        return False
    value = re.sub(r"(?:不含|不属于|不涉及|未采用|不包含|并非|不作|无须|不作出|未作出|未作|无需)(?:任何)?(?:未来)?(?:盈利)?(?:备考|预测|模拟|预估|假设)", "", value)
    indicators = r"合并|财务|资产|负债|利润|收入|收益|现金|指标|数值|金额|资本结构|报表|净额|数据"
    return bool(re.search(
        r"^\s*(?:备考|模拟|预测|盈利预测|假设情景)\s*$|[（(](?:发行后)?(?:备考|模拟|预测)[）)]|"
        r"(?:备考|模拟|预测|预估|预计)(?:的|期末|口径)?(?:" + indicators + r")|"
        r"(?:财务|盈利|业绩|金额|规模|现金流|备考)(?:模拟|预估|预测)|"
        r"(?:本期债券)?发行后(?:预计|假设|备考|模拟|的)?(?:" + indicators + r")|"
        r"假设(?:本次|本期|该笔|发行人|债券|交易|融资|情形|调整|发行)", value))


FINANCIAL_SUBJECTS = ("担保人", "担保方", "保证人", "担保机构", "信用增进机构", "增信机构",
                      "被担保人", "控股股东", "参股公司", "子公司", "关联方")
REPORT_TOPIC = r"偿债能力|偿债指标|财务|资产负债表|利润表|现金流量表|经营状况"
PROJECTION_RESULT = r"(?:增加|增长|上升|提高|提升|升|增|降低|减少|下降|降|减|调整|变动)(?:至|到|为)|变为|达到"
ISSUER_ROLE = re.compile(r"(发行人|本公司)(?:及其|与其|及|和|与)(?:所有|所属|下属|各)?子公司(?:的)?合并")


def disclosure_table_titles(doc):
    """Keep physical table captions and the source paragraphs used to bind financial subjects."""
    titles = {}
    recent = []
    previous_section = None
    profile = None
    blocks = [(p.get("order", 0), False, p) for p in doc.get("paragraphs", []) if isinstance(p, dict)]
    blocks += [(t.get("order", 0), True, t) for t in doc.get("tables", []) if isinstance(t, dict)]
    for _, is_table, block in sorted(blocks, key=lambda b: b[0]):
        section = (block.get("story"), tuple(block.get("section", [])))
        if section != previous_section or block.get("role") == "heading":
            recent.clear()
            profile = None
        previous_section = section
        if not is_table:
            location = block.get("locator") or {}
            if "paragraph" in location:
                introduction = disclosure_owner.profile_intro(block.get("text", ""), location)
                if introduction:
                    profile = introduction
                elif profile:
                    alias = disclosure_owner.profile_alias(block.get("text", ""), profile)
                    if alias:
                        profile = dict(profile, alias=alias)
                titles[(location.get("part"), "paragraph", location["paragraph"])] = (block.get("text", ""), profile)
            if block.get("role") != "heading" and block.get("text", "").strip():
                recent.append(block)
                recent = recent[-4:]
            continue
        locator = block.get("locator") or {}
        if isinstance(locator, dict) and "table" in locator:
            options = [(block.get("title", ""), locator), (block.get("caption", ""), locator),
                       *((p["text"], p.get("locator", {})) for p in reversed(recent))]
            for title, source in options:
                clean = compact(title)
                if 0 < len(clean) <= 150 and re.search(REPORT_TOPIC, clean) and not re.search(r"[。；;].+", clean):
                    titles[(locator.get("part"), locator["table"])] = {"text": title, "locator": source}
                    break
        recent.clear()
    return titles


def disclosure_context(candidate, titles, scope, entities=None):
    """Bind the physical table's substantive title and the metric's reporting scope."""
    location = candidate.get("locator") or {}
    title = titles.get((location.get("part"), location.get("table"))) if isinstance(location, dict) else None
    result = dict(candidate, metric_scope=scope)
    if title and title["text"] != candidate["anchor"].get("table_caption"):
        result["disclosure_title"] = title
    if candidate.get("kind") == "narrative_number" and entities is not None:
        anchor = candidate["anchor"]
        record = candidate.get("number") or candidate.get("gold_number") or {}
        text, profile = titles.get((location.get("part"), "paragraph", location.get("paragraph")), ("", None))
        start = location.get("start") if text else record.get("start")
        text = text or anchor.get("quote_hint", "")
        if isinstance(start, int) and 0 <= start <= len(text):
            owner = disclosure_owner.attribute(text[:start], compact(anchor.get("metric_label")), entities,
                                               FINANCIAL_SUBJECTS, profile, location)
            if owner:
                result["issuer_attribution"] = owner
    return result


def financial_owner(text, subjects, metric):
    # A guarantor can appear in the issuer's narrative without owning the
    # disclosed metric. Bind the party to the financial noun in the same clause.
    text = ISSUER_ROLE.sub(r"\1合并", compact(text))
    for subject in subjects:
        if subject not in text:
            continue
        term = "(?:" + REPORT_TOPIC + ("|" + re.escape(metric) if metric else "") + ")"
        attribution = (r"(?:的|其|合并(?:报表)?|本部|报表|口径|当前|实际|期末|报告期(?:内|末)?|"
                       r"最近[一二三四五六七八九十两0-9年及期末度至]+|短期|长期|主要|基本|整体|各项)*")
        if re.search(re.escape(subject) + attribution + term, text):
            return True
    return False


CLAUSE_BOUNDARY = re.compile(r"(?<!\d)[,，]|[,，](?!\d)")


def value_clauses(quote, record):
    """Use the locator within the quoted sentence, including when both values are identical."""
    raw = compact(record.get("raw"))
    start, end = record.get("start"), record.get("end")
    exact = (isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(quote)
             and raw and compact(quote[start:end]) == raw)
    segments = list(re.finditer(r"[^；;。！？!?]+", quote))
    for segment in segments:
        normalized = compact(segment[0])
        if exact:
            if not segment.start() <= start < end <= segment.end():
                continue
            offsets = [len(compact(quote[segment.start():start]))]
        else:
            offsets = [m.start() for m in re.finditer(re.escape(raw), normalized)] if raw else []
        if not offsets and not raw:
            yield normalized, None, normalized
        for offset in offsets:
            prefix, suffix = normalized[:offset], normalized[offset + len(raw):]
            local = CLAUSE_BOUNDARY.split(prefix)[-1] + raw + CLAUSE_BOUNDARY.split(suffix, maxsplit=1)[0]
            yield normalized, prefix, local


def projected_value(sentence, prefix):
    """A dated pre-issue base can be actual even in a sentence stating a future result."""
    if prefix is None:
        return pro_forma_context(sentence)
    transition = re.search(r"(?:将|预计将?|预期将?)(?:由|从)", prefix)
    if transition:
        if re.search(PROJECTION_RESULT, prefix[transition.end():]):
            return True
        # A two-stage projection can also say 将由 X 增至 Y. Its first number
        # needs an actual reporting date or stated financial-statement base.
        if not re.search(r"\d", prefix[transition.end():]):
            basis = prefix[:transition.start()]
            dated = re.search(r"20\d{2}年(?:\d{1,2}月(?:\d{1,2}日|末)?)?|(?:报告|本|当|最近一)期末|截至.{0,18}末", basis)
            reported = re.search(r"报表|实绩|实际披露|审计|基准|截至", basis)
            return not (dated and reported)
    if re.search(r"(?:将|预计将?|预期将?)(?:进一步)?(?:" + PROJECTION_RESULT + ")", prefix):
        return True
    latest = CLAUSE_BOUNDARY.split(prefix)[-1]
    if re.search(r"实际|截至.{0,12}末|历史披露", latest) and not pro_forma_context(latest):
        return False
    return bool(pro_forma_context(prefix) or re.match(r"^(?:若|如果|假设)(?:本次|本期|该笔|发行人|债券|交易|融资)", prefix))


def inherited_parent_statement_ended(sections, title):
    """A report-specific heading cannot supply parent scope to a new general summary."""
    parent = r"母公司|公司本部|本部口径"
    if re.search(parent, title):
        return False
    last_parent = next((i for i in reversed(range(len(sections))) if re.search(parent, sections[i])), None)
    if last_parent is None or not re.search(r"资产负债表|现金流量表|利润表|损益表", sections[last_parent]):
        return False
    summary = r"财务指标|财务数据|偿债指标|偿债能力分析|盈利能力分析"
    if not any(re.search(summary, s) for s in [*sections[last_parent + 1:], title]):
        return False
    return not any(re.search(parent, s) and not re.search(r"资产负债表|现金流量表|利润表|损益表", s)
                   for s in sections[:last_parent])


def issuer_disclosure(position, entities, scope=None):
    scope = scope or position.get("metric_scope")
    a = position["anchor"]
    sections = a.get("section", [])
    caption = a.get("table_caption", "")
    title = position.get("disclosure_title", {}).get("text", "")
    header = a.get("column", {}).get("header", "")
    metric = compact(a.get("metric_label") or a.get("row_label"))
    own = {compact(v) for v in [entities.get("issuer"), *entities.get("issuer_aliases", []), "发行人", "本公司"] if v}
    external = {compact(v) for v in [*entities.get("related_allowed", []), *entities.get("foreign_entities", [])]
                if v and compact(v) not in own}
    if scope == "parent" and position.get("kind") == "table_cell" and inherited_parent_statement_ended(sections, title or caption):
        return False
    if pro_forma_context(header):
        return False
    if not re.search(r"实际|实绩|历史财务", header or caption):
        if any(pro_forma_context(s) for s in (title, caption, *sections)):
            return False
    foreign_subjects = (*FINANCIAL_SUBJECTS, *external)
    issuer_subjects = own - {"公司", "集团", "企业"}
    def outside(text):
        return (financial_owner(text, foreign_subjects, metric) or any(name in compact(text) for name in external)
                or bool(re.search(r"同行业比较|同行业对比|同业对比", text)))
    if any(outside(s) for s in (title, caption)):
        return False
    outside_section = any(outside(s) for s in sections)
    quote = a.get("quote_hint", "")
    if not quote:
        return not outside_section or any(financial_owner(s, issuer_subjects, metric) for s in (title, caption))
    number = position.get("number") or position.get("gold_number") or position.get("old_number") or {}
    owner = position.get("issuer_attribution", {}).get("status")
    if owner == "external":
        return False
    contexts = list(value_clauses(quote, number))
    return bool(contexts) and all(not projected_value(sentence, prefix)
                                  and (owner == "ambiguous" or not financial_owner(local, foreign_subjects, metric))
                                  and (not outside_section or owner in ("issuer", "ambiguous") or financial_owner(local, issuer_subjects, metric))
                                  for sentence, prefix, local in contexts)


def collect_positions(old_doc, gold_doc, metric, before, target, finder, entities=None, titles=None, *, metrics=()):
    args = {"labels": metric_labels(metric), "scope": metric["scope"], "unit": metric.get("unit")}
    titles = titles if titles is not None else {id(d): disclosure_table_titles(d) for d in (old_doc, gold_doc) if d}
    def find(doc, when, arguments):
        candidates = finder(doc, **arguments, period=when, glossary_terms=document_terms(doc), metrics=metrics)
        accepted = []
        for candidate in candidates:
            candidate = disclosure_context(candidate, titles.get(id(doc), {}), metric["scope"], entities or {})
            if issuer_disclosure(candidate, entities or {}):
                accepted.append(candidate)
        return accepted
    old_period = metric_period(before, metric) if before else None
    current_period = metric_period(target, metric)
    old = find(old_doc, old_period, args) if old_period else []
    if metric["key"] == "consolidated.operating_revenue" and not old and old_period:
        total = find(old_doc, old_period, dict(args, labels=["营业总收入"]))
        if any(compact(p["anchor"].get("row_label")) == "营业总收入" for p in total):
            old = total
            args["labels"] = [*args["labels"], "营业总收入"]
    displays = [p for p in old if usable_number(p["number"])]
    matches = find(gold_doc, current_period, args) if gold_doc else old
    grouped = defaultdict(list)
    for p in old:
        grouped[historical_signature(p)].append(p)
    positions = []
    for candidate in matches:
        p = plain(candidate)
        num = p.pop("number")
        if not gold_doc:
            p["old_number"] = num
            if p["kind"] == "table_cell":
                p["anchor"]["column"] = {"period": current_period}
            else:
                p["anchor"]["period"] = current_period
            p["target_projected_from_history"] = True
        else:
            p["gold_number"] = num
            if p["kind"] == "table_cell":
                p["anchor"]["column"] = {**p["anchor"].get("column", {}), "period": current_period}
            prior = grouped[historical_signature(p)]
            if len(prior) == 1:
                p["old_number"] = plain(prior[0]["number"])
        positions.append(p)
    return positions, displays


def display_format(displays, metric):
    eligible = [p["number"] for p in displays if (p["number"]["unit"] == metric["unit"] if metric.get("unit")
                else p["number"]["unit"] in MONEY)]
    if not eligible:
        return None
    # The most frequent historical rendering wins. Break ties in document order.
    formats = Counter((n["unit"], n["decimal_places"]) for n in eligible)
    return formats.most_common(1)[0][0]


def track_component(index, scope, account, row, entity_names):
    statement, label, *aliases = ACCOUNTS[account]
    source, candidates, reason = find_source(index, scope, label, aliases, statement, entity_names)
    if candidates:
        row.setdefault("source_candidates", {})[account] = candidates
    if source:
        row.setdefault("components", {})[scope + "." + account] = source
    return source, reason


def formula_value(index, old_doc, metric, row, entity_names):
    notes = formula_notes(old_doc, metric_labels(metric))
    scope = metric["scope"]
    row["formula"] = {"from": "historical_note" if notes else "default",
                      "expr": notes[0][0] if notes else metric["default_formula"],
                      "note": notes[0][1] if notes else None}
    allowed = set(metric["components"])
    if "operating_revenue" in allowed:
        allowed.add("total_operating_revenue")
    formula, needed = parse_formula(row["formula"]["expr"], allowed, percentage=metric["unit"] == "PERCENT")
    parsed = rendered_formula(formula, scope)
    if len(notes) > 1:
        row["formula"]["historical_notes"] = [note for _, note in notes]
        for expression, _ in notes[1:]:
            other, _ = parse_formula(expression, allowed, percentage=metric["unit"] == "PERCENT")
            if rendered_formula(other, scope) != parsed:
                raise ValueError("历史稿提供多条不同的指标公式")
    row["formula"]["source_expression"] = row["formula"]["expr"]
    row["formula"]["expr"] = parsed + (" * 100" if metric["unit"] == "PERCENT" else "")
    values, missing, proof_groups = {}, [], []
    for key in needed:
        source, reason = track_component(index, scope, key, row, entity_names)
        if source:
            values[key] = amount(source)
        elif key == "ebitda" and "冲突" not in reason:
            nested_notes = formula_notes(old_doc, ("EBITDA", "EBITDA，即息税折旧摊销前利润", "息税折旧摊销前利润"))
            if len(nested_notes) > 1:
                raise ValueError("历史稿提供多条不同的 EBITDA 定义")
            nested_expr = nested_notes[0][0] if nested_notes else EBITDA_DEFINITION
            row["formula"]["ebitda_definition"] = {"expr": nested_expr, "from": "historical_note" if nested_notes else "default"}
            subtree, subkeys = parse_formula(nested_expr, allowed - {"ebitda"})
            for subkey in subkeys:
                entry, why = track_component(index, scope, subkey, row, entity_names)
                if entry:
                    values[subkey] = amount(entry)
                else:
                    missing.append(ACCOUNTS[subkey][1] + "：" + why)
                    if "未在本期财务材料中定位" in why and "未在本期财务材料中定位" in reason:
                        # The direct EBITDA line is an alternative to constructing it from its components.
                        proof_groups.append(("ebitda", subkey))
            if all(k in values for k in subkeys):
                values[key] = evaluate(subtree, values)
        else:
            missing.append(ACCOUNTS[key][1] + "：" + reason)
            if "未在本期财务材料中定位" in reason:
                proof_groups.append((key,))
    if missing:
        raise MissingComponents(missing, proof_groups)
    exact = evaluate(formula, values)
    return exact * (100 if metric["unit"] == "PERCENT" else 1)


def mark_unresolved(row, reason):
    row.update(verification_status="unresolved", reason=reason)
    return row


def compare_gold(row, exact, kind, has_gold, pending_policy):
    ambiguous_owner = any(p.get("issuer_attribution", {}).get("status") == "ambiguous" for p in row["positions"])
    if not has_gold:
        row["gold_check"] = {"result": "unavailable"}
        if ambiguous_owner:
            mark_unresolved(row, "目标位置存在尚未区分的财务主体或业务口径")
        return
    statuses = []
    for p in row["positions"]:
        value = p.get("gold_number", {})
        if p.get("issuer_attribution", {}).get("status") == "ambiguous":
            status = "unresolved"
        elif kind == "pending":
            status = "agrees" if value.get("status") == "marker" and value.get("marker") == PENDING[pending_policy] else "differs"
        elif usable_number(value) and (value["unit"] in MONEY if kind == "money" else value["unit"] == kind):
            shown = round_exact(exact / UNITS[value["unit"]], value["decimal_places"])
            status = "agrees" if Decimal(shown) == Decimal(str(value["value"])) else "differs"
        else:
            status = "unresolved"
        p["gold_result"] = status
        statuses.append(status)
    result = ("unlocated" if not statuses else "differs" if "differs" in statuses
              else "unresolved" if "unresolved" in statuses else "agrees")
    row["gold_check"] = {"result": result}
    if result in {"differs", "unresolved"}:
        previous = row.get("reason", "")
        why = "目标稿与独立财务来源或预期行为未能逐处核对一致"
        if ambiguous_owner:
            why += "；目标位置存在尚未区分的财务主体或业务口径"
        mark_unresolved(row, (previous + "；" if previous else "") + why)


def build_metric(index, old, gold, metric, positions, displays, entity_names=(), pending_policy="other"):
    row = {"key": metric["key"], "positions": positions, "applicability": "applicable",
           "verification_status": "verified"}
    row["gold_check"] = {"result": ("unavailable" if not gold else "unresolved" if positions else "unlocated")}
    has_disclosure = positions or displays or mentioned(old, metric) or (gold and mentioned(gold, metric))
    if not has_disclosure and old.get("tables") and (not gold or gold.get("tables")):
        row.update(applicability="not_applicable", verification_status="not_applicable",
                   reason="原稿及可用标准稿的表格和正文均未披露该指标", gold_check={"result": "not_applicable"})
        return row
    display = display_format(displays, metric)
    missing_why = ""
    try:
        if metric.get("default_formula"):
            exact = formula_value(index, old, metric, row, entity_names)
        else:
            label, *aliases = metric_labels(metric)
            source, candidates, missing_why = find_source(index, metric["scope"], label, aliases, metric["statement"], entity_names)
            # Only use total operating revenue when history explicitly discloses that line instead.
            if not candidates and metric["key"] == "consolidated.operating_revenue" and any(
                compact(p["anchor"].get("row_label")) == "营业总收入" for p in displays
            ):
                source, candidates, missing_why = find_source(index, metric["scope"], "营业总收入", (), metric["statement"], entity_names)
            if candidates:
                row["source_candidates"] = {metric["key"]: candidates}
            if not source:
                raise ValueError(missing_why)
            row["source"] = source
            exact = amount(source)
    except ValueError as exc:
        why = str(exc)
        absent = None
        if isinstance(exc, MissingComponents) and metric.get("conditional") and "冲突" not in why and "主体与" not in why:
            absent = prove_missing(index, exc.proof_groups)
            if absent:
                row["absence_evidence"] = absent
            else:
                why += "；现有材料的完整读取或科目缺失无法证实"
                row["applicability"] = "unresolved"
        if isinstance(exc, InvalidDenominator) or absent:
            row.update(applicability="not_derivable", expected_behavior="pending_marker", reason=why)
            if positions:
                compare_gold(row, None, "pending", bool(gold), pending_policy)
            else:
                mark_unresolved(row, why + "；未定位目标期披露位置")
        else:
            mark_unresolved(row, why)
        return row
    records = [row["source"]] if "source" in row else list(row.get("components", {}).values())
    grades = [r.get("grade", "B") for r in records]
    row["source_grade"] = max(grades or ["B"])
    if not display:
        return mark_unresolved(row, "已取得财务来源，历史稿同指标的单位或显示精度未定位")
    unit, places = display
    row["expected"] = {"value": round_exact(exact / UNITS[unit], places), "unit": unit, "decimal_places": places}
    if not positions:
        return mark_unresolved(row, "已取得本期财务来源，目标期披露位置未定位")
    compare_gold(row, exact, metric.get("unit", "money"), bool(gold), pending_policy)
    return row


def build_draft(case, index, old_doc, gold_doc, finder, manifest_entities=None, entity_coverage=None):
    target = case["inputs"]["target"]["reporting_cutoff"]
    historical = case["inputs"].get("source_cutoff")
    metrics = read_json(CATALOG)["metrics"]
    document = {"version": "core-metrics-v1", "metric_set": "core-27-v1", "status": "draft",
                "verification_mode": "automated", "case_id": case["case_id"],
                "entities": infer_entities(old_doc, gold_doc, manifest_entities),
                "entity_coverage": entity_coverage or {"status": "unavailable", "reason": "尚无本案独立主体名单"},
                "periods": {"stock_target": target, "flow_target": {"start": target[:4] + "-01-01", "end": target},
                            "glossary_terms": document_terms(gold_doc or {})}, "metrics": []}
    titles = {id(d): disclosure_table_titles(d) for d in (old_doc, gold_doc) if d}
    for metric in metrics:
        positions, displays = collect_positions(old_doc, gold_doc, metric, historical, target, finder,
                                               document["entities"], titles, metrics=metrics)
        entity_names = [document["entities"]["issuer"], *document["entities"]["issuer_aliases"]]
        row = build_metric(index, old_doc, gold_doc, metric, positions, displays, entity_names, case.get("pending_policy", "other"))
        document["metrics"].append(row)
    assign_position_ids(document)
    return document


def assign_position_ids(document):
    counter = 0
    for row in document["metrics"]:
        for position in row["positions"]:
            counter += 1
            position["pos_id"] = f"C{counter:03d}"


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(plain(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    else:
        text = str(value)
    if len(text) > 31000:
        text = text[:30800] + "…（完整证据见本版本草案 JSON）"
    return text


def review_rows(document, revision, *, legacy_order=False):
    if not legacy_order:
        # A reopened JSON object has the key order of the canonical on-disk bytes.
        document = json.loads(canonical(document))
    definitions = {m["key"]: m for m in read_json(CATALOG)["metrics"]}
    counts = Counter(m["verification_status"] for m in document["metrics"])
    info = [
        ("项目", "内容"),
        ("案例", document["case_id"]), ("版本", revision),
        ("草案 SHA-256", hashlib.sha256(canonical(document)).hexdigest()),
        ("核验方式", "程序核验。财务材料提供期望值，标准稿用于定位和交叉核对。"),
        ("核验状态", counts), ("金额与精度", "分项使用材料原数，按历史稿的单位与精度四舍五入。"),
        ("证据位置", "指标行列出来源，位置表每行对应一次披露，公式表列出原文和原始分项。"),
        ("登记", "指标表的决定列可填 source_wins、not_derivable 或 unresolved，备注列填写依据。"),
        ("冻结", "未决行保留理由。核验通过且与标准稿冲突的行需要明确的处理依据。"),
    ]
    entities = [("项目", "名称／期间术语", "建议值与依据")]
    if document.get("entity_coverage"):
        entities.append(("主体名单核验", "覆盖状态与出处", document["entity_coverage"]))
    for key, value in document["entities"].items():
        if isinstance(value, list):
            entities.extend(("主体", key, item) for item in value)
        else:
            entities.append(("主体", key, value))
    for key in ("stock_target", "flow_target"):
        entities.append(("案例目标", key, document["periods"][key]))
    for key, value in document["periods"]["glossary_terms"].items():
        entities.append(("标准稿释义", key, value))
    metric_rows = [("指标键", "指标", "主体口径", "期间类型", "适用性", "核验状态", "建议期望值", "单位", "小数位",
                    "来源等级", "财务材料与来源定位", "位置数", "与标准稿核对", "理由／证据缺口",
                    "不可推导时的期望行为")]
    position_rows = [("指标键", "位置编号", "类型", "章节", "表题／指标", "行标签／引文", "目标期间", "锚点",
                      "原文定位", "历史稿显示值", "标准稿显示值", "与来源核对")]
    formula_rows = [("指标键", "公式来源", "注释原文", "表达式", "补充分项定义", "分项", "材料哈希",
                     "来源定位", "原始值", "单位", "等级")]
    for row in document["metrics"]:
        metric = definitions[row["key"]]
        exp, form = row.get("expected") or {}, row.get("formula", {})
        evidence = []
        for label, candidates in row.get("source_candidates", {}).items():
            for record in candidates:
                evidence.append(f'{label}  {record["material_sha256"]} / {record["locator"]}  {record["value"]} {record["unit"]}')
        if not evidence and row.get("source"):
            evidence.append(cell_text(row["source"]))
        metric_rows.append((row["key"], metric["label"], metric["scope"], metric["period_kind"], row["applicability"],
                            row["verification_status"], exp.get("value"), exp.get("unit"), exp.get("decimal_places"),
                            row.get("source_grade"), "\n".join(evidence), len(row["positions"]), row.get("gold_check"),
                            row.get("reason"), row.get("expected_behavior")))
        for p in row["positions"]:
            anchor = p["anchor"]
            position_rows.append((row["key"], p["pos_id"], p["kind"], anchor.get("section"),
                                  anchor.get("table_caption", anchor.get("metric_label")),
                                  anchor.get("row_label", anchor.get("quote_hint")),
                                  anchor.get("column", {}).get("period", anchor.get("period")), anchor,
                                  p.get("locator"), p.get("old_number"), p.get("gold_number"), p.get("gold_result")))
        if form:
            parts = row.get("components") or {"": {}}
            for key, record in parts.items():
                formula_rows.append((row["key"], form.get("from"), form.get("note"), form.get("expr"),
                                     form.get("ebitda_definition"), key, record.get("material_sha256"),
                                     record.get("locator"), record.get("value"), record.get("unit"), record.get("grade")))
    result = {}
    for name, sheet in zip(SHEETS, (info, entities, metric_rows, position_rows, formula_rows)):
        result[name] = [[cell_text(s) for s in row] + (list(DECISION_COLUMNS) if i == 0 else ["", "", ""])
                        for i, row in enumerate(sheet)]
    return result


def write_review(path, document, revision, decisions=None):
    book = Workbook()
    book.remove(book.active)
    for name, rows in review_rows(document, revision).items():
        sheet = book.create_sheet(name)
        sheet.freeze_panes = "C2" if name in {"指标", "位置", "公式"} else "A2"
        sheet.sheet_view.showGridLines = False
        widths = []
        for i, row in enumerate(rows, 1):
            action = (decisions or {}).get(row[0]) if name == "指标" and i > 1 else None
            if action:
                row[-3:] = [action["decision"], "", action["reason"]]
            for j, text in enumerate(row, 1):
                cell = sheet.cell(i, j, text)
                cell.data_type = "s"  # Quoted extracts, formulas in notes and labels are text, including '='.
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if i == 1:
                    cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF", size=10)
                    cell.fill = PatternFill("solid", fgColor="204B59")
                elif j > len(row) - 3:
                    cell.fill = PatternFill("solid", fgColor="EEF5FA")
                if i == 1:
                    widths.append(12)
                widths[j - 1] = max(widths[j - 1], min(65, 3 + sum(2 if ord(c) > 255 else 1 for c in text[:80])))
        sheet.auto_filter.ref = sheet.dimensions
        for j, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(j)].width = width
        sheet.row_dimensions[1].height = 30
    try:
        book.save(path)
    finally:
        book.close()


def verify_review(path, document, revision, *, legacy_order=False):
    expected = review_rows(document, revision, legacy_order=legacy_order)
    decisions = {}
    with Path(path).open("rb") as stream:
        book = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
        try:
            if list(book.sheetnames) != list(SHEETS):
                raise ValueError("CORE_SHEET_MISMATCH")
            for name in SHEETS:
                observed = book[name]
                projected = expected[name]
                if (observed.max_row, observed.max_column) != (len(projected), len(projected[0])):
                    raise ValueError("CORE_SHEET_MISMATCH")
                for i, (cells, wanted) in enumerate(zip(observed.rows, projected, strict=True)):
                    if any(cell.data_type == "f" for cell in cells):
                        raise ValueError("CORE_SHEET_MISMATCH")
                    line = [cell_text(c.value) for c in cells]
                    if name != "指标" or not i:
                        if line != wanted:
                            raise ValueError("CORE_SHEET_MISMATCH")
                        continue
                    if line[:-3] != wanted[:-3]:
                        raise ValueError("CORE_SHEET_MISMATCH")
                    decision, modification, note = (s.strip() for s in line[-3:])
                    if modification or (not decision and note):
                        raise ValueError("CORE_REVIEW_DECISION_INVALID")
                    if decision:
                        if decision not in {"source_wins", "not_derivable", "unresolved"} or not note:
                            raise ValueError("CORE_REVIEW_DECISION_INVALID")
                        decisions[line[0]] = {"decision": decision, "reason": note}
        finally:
            book.close()
    return decisions


def material_context(case, materials, gold_path, home):
    from scripts.eval.core.sources import build_source_index
    from scripts.eval.scorers.update.docx_model import read_docx

    source = next(m for m in materials if m["role"] == "historical")
    if source["ext"] != ".docx":
        raise ValueError("CORE_HISTORICAL_FORMAT_UNSUPPORTED")
    old = read_docx(source["path"])
    gold = read_docx(gold_path) if gold_path else None
    financial = [dict(m) for m in materials if m["role"] in FINANCIAL_ROLES]
    index = build_source_index(financial, case["inputs"]["target"]["reporting_cutoff"])
    return old, gold, index


def artifact_dir(home, case):
    prefix = "holdout/" if case["split"] == "holdout" else ""
    return private_path(home, "private://" + prefix + "core/" + case["case_id"])


def write_draft(document, root, revision):
    if revision < 1:
        raise ValueError("CORE_REVISION_INVALID")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    draft = root / f"core-draft-v{revision}.json"
    sheet = root / f"core-review-v{revision}.xlsx"
    content = canonical(document)
    if draft.exists() and draft.read_bytes() != content and (root / f"core-metrics-v{revision}.json").exists():
        raise ValueError("CORE_REVISION_CONFLICT")
    decisions = {}
    if draft.exists() and draft.read_bytes() == content and sheet.exists():
        try:
            verify_review(sheet, document, revision)
            return draft, sheet
        except ValueError as exc:
            if str(exc) != "CORE_SHEET_MISMATCH" or (root / f"core-metrics-v{revision}.json").exists():
                raise
        # Migrate an intact, unsealed older workbook only after validating every
        # visible cell against the former ordering. Carry over its decisions.
        decisions = verify_review(sheet, document, revision, legacy_order=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        tmp = Path(tmp)
        review, data = tmp / sheet.name, tmp / draft.name
        write_review(review, document, revision, decisions)
        verify_review(review, document, revision)
        data.write_bytes(content)
        os.chmod(review, 0o600)
        os.chmod(data, 0o600)
        os.replace(review, sheet)
        os.replace(data, draft)
    return draft, sheet


def args_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--case-dir", type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--version", type=int, default=1)
    return parser


def main():
    parser = args_parser()
    parser.add_argument("--verify-sheet", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.verify_sheet:
        # This subprocess exchanges optional non-public decisions through a captured pipe.
        draft = args.verify_sheet.with_name(f"core-draft-v{args.version}.json")
        document = read_json(draft)
        if document["case_id"] != args.case or document["status"] != "draft":
            raise ValueError("CORE_SHEET_MISMATCH")
        print(json.dumps(verify_review(args.verify_sheet, document, args.version), ensure_ascii=True))
        return
    from scripts.eval.scorers.update.align import find_metric_positions

    home, case, materials, gold = case_inputs(args.case, args.case_dir, args.home)
    old_doc, gold_doc, index = material_context(case, materials, gold, home)
    identities, coverage = entity_evidence(home, case, materials)
    document = build_draft(case, index, old_doc, gold_doc, find_metric_positions, identities, coverage)
    write_draft(document, artifact_dir(home, case), args.version)
    print(json.dumps({"case_id": args.case, "revision": args.version, "metrics": len(document["metrics"]),
                      "verification": Counter(r["verification_status"] for r in document["metrics"])}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc) if re.fullmatch(r"[A-Z][A-Z_]{3,70}", str(exc)) else "CORE_DRAFT_FAILED", file=sys.stderr)
        raise SystemExit(1) from None
