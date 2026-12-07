"""Exact account lookup by statement format, using the versioned finance rule pack."""
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata


_python_root = Path(__file__).resolve().parents[1]
# Installed helpers and their read-only rules share the same application directory.
RULEPACK = _python_root / "rulepack"
if not RULEPACK.is_dir():
    RULEPACK = _python_root.parent / "rulepack"
PACK = RULEPACK / "finance"
PREFIX = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|\(?[一二三四五六七八九十0-9]+[).、]|其中:|加:|减:|[△☆#*]+)")
SUFFIX = re.compile(r'\((?:(?:净亏损|亏损|损失和亏损|损失)以.{0,3}["“]?[-－—]["”]?号填列|注[0-9]*|附注[^)]*)\)$')


@lru_cache(maxsize=5)
def rulepack(name):
    if name not in {"formats", "accounts", "tables", "indicators", "notes"}:
        raise ValueError("unknown finance rule pack")
    return json.loads((PACK / (name + ".yaml")).read_text(encoding="utf-8"))


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or "")))


def normalize_label(text):
    value = compact(text)
    while True:
        trimmed = PREFIX.sub("", value)
        if trimmed == value:
            return SUFFIX.sub("", value).rstrip(":")
        value = trimmed


def detect_format(labels):
    labels = {normalize_label(s) for s in labels}
    formats = rulepack("formats")
    votes = sorted(((len(labels.intersection(v["signature"])), k) for k, v in formats.items()
                    if isinstance(v, dict) and "signature" in v), reverse=True)
    if not votes or votes[0][0] < 3 or len(votes) > 1 and votes[1][0] >= 2:
        return None
    return votes[0][1]


@lru_cache(maxsize=8)
def _index(form):
    out = {}
    for statement, accounts in rulepack("accounts").get(form, {}).items():
        for key, names in accounts:
            for name in names.split("|"):
                out.setdefault(normalize_label(name), set()).add((key, statement))
    return out


def account_matches(label, form):
    return _index(form).get(normalize_label(label), ())


def account(label, form, statement=None):
    matches = account_matches(label, form)
    hits = {item for item in matches if statement is None or item[1] == statement}
    return next(iter(hits)) if len(hits) == 1 else None


def scope_of(text):
    value = compact(text)
    scopes = {name for name in ("合并", "母公司") if name in value}
    return next(iter(scopes)) if len(scopes) == 1 else None


UNIT = r"(?:百万元|亿元|万元|千元|元)"
UNIT_NAME = re.compile(r"(?:金额单位|货币单位|单位)[:为]?(?:人民币)?(" + UNIT + r")|[(]((?:人民币)?" + UNIT + r")[)]")


def unit_of(*headers):
    units = {a or b.removeprefix("人民币") for header in headers for a, b in UNIT_NAME.findall(compact(header))}
    return (units.pop(), None) if len(units) == 1 else (None, "UNIT_CONFLICT" if units else "UNIT_MISSING")


def statement_of(title):
    title = compact(title)
    choices = {"资产负债": "balance_sheet", "利润": "income_statement",
               "损益": "income_statement", "现金流量": "cash_flow"}
    hits = {v for k, v in choices.items() if k in title}
    return next(iter(hits)) if len(hits) == 1 else None
