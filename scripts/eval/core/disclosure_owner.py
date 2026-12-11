"""Attribute a financial value to the subject declared before its physical text position."""

from functools import lru_cache
import re
import unicodedata


def compact(value):
    return "".join(unicodedata.normalize("NFKC", value or "").split())


COMPANY = r"[\u3400-\u9fffA-Za-z0-9·()]{2,65}?(?:有限责任公司|股份有限公司|有限公司|集团公司)"
FINANCIAL = r"(?:总?资产|总?负债|净资产|所有者权益|营业|投资收益|净利润|现金流|财务指标|流动比率|速动比率|销售费用|管理费用|财务费用|应付债券|毛利率)"
REPORTING_SUBJECT = re.compile(r"^(?:的|实际|同期|当期|本期|期末|实现(?:的)?|合并(?:财务)?(?:报表|口径)?|报表|口径|整体|主要|共同披露的)*" + FINANCIAL)
REPORT = re.compile(r"^(?:编制|披露|公布|发布)的?([^,，。；;]{0,28}?)(?:财务报表|财务报告|季度报告|半年度报告|年度报告)")
JOINT = re.compile(r"(?:及|和|与|以及)$")
PROXY = ("该公司", "该企业", "该集团")


def profile_intro(text, locator):
    text = compact(text)
    name = re.match(COMPANY, text)
    if not name:
        return None
    relation = text[name.end():]
    if re.match(r"(?:系|为)发行人(?:的)?控股股东", relation):
        return {"name": name[0], "basis": "controlling_shareholder", "locator": locator}
    if (re.match(r"(?:成立|设立)(?:于|时间)", relation)
            and re.search(r"发行人(?:直接|间接|合计|累计|共)?持有(?:其|该公司)[^，,。；;]{0,30}(?:股权|股份)", relation)):
        return {"name": name[0], "basis": "investee_profile", "locator": locator}
    return None


def profile_alias(text, profile):
    match = re.match(r"^([\u3400-\u9fff]{2,18}?(?:集团|公司))(?:的)?主营业务", compact(text))
    if not match:
        return None
    alias = match[1]
    # A separately introduced business description corroborates the short name.
    # Its characters must also occur in order in the named legal entity.
    available = iter(profile["name"])
    return alias if all(ch in available for ch in alias) else None


@lru_cache(maxsize=128)
def subjects_pattern(names):
    return re.compile("|".join(re.escape(n) for n in sorted(names, key=lambda x: (-len(x), x))))


def segment_margin(prefix):
    sentence = re.split("[。；;！？!?]", prefix)[-1]
    state = None
    for metric in re.finditer(r"(?:营业|销售)?毛利率", sentence):
        clue = sentence[:metric.start()]
        if re.search(r"(?:综合|整体|合并|发行人|本公司)(?:的)?$", clue):
            state = "issuer"
        elif re.search(r"(?:业务|板块|产品|分部)(?:的)?$", clue):
            state = "ambiguous" if re.search(r"(?:主营|主要)业务(?:的)?$", clue) else "external"
    return state


def attribute(prefix, metric, entities, roles, profile, locator):
    own = {compact(x) for x in [entities.get("issuer"), *entities.get("issuer_aliases", []), "发行人", "本公司"] if x}
    own -= {"公司", "集团", "企业"}
    external = {compact(x) for x in [*roles, *entities.get("related_allowed", []), *entities.get("foreign_entities", [])] if x} - own
    if profile and profile["name"] not in own:
        external.update(s for s in [profile["name"], profile.get("alias")] if s)
    text = re.sub(r"(发行人|本公司)(?:及其|与其|及|和|与)(?:所有|所属|下属|各)?子公司(?:的)?合并", r"\1合并", compact(prefix))
    matches = list(subjects_pattern(tuple(sorted(own | external | set(PROXY)))).finditer(text))
    evidence = None
    for i, subject in enumerate(matches):
        name, tail = subject[0], text[subject.end():]
        role = "issuer" if name in own else "external" if name in external or profile else "ambiguous"
        source = profile["locator"] if profile and name in (*PROXY, profile["name"], profile.get("alias")) else locator
        report = REPORT.match(tail)
        if report and not any(s in report[1] for s in own) and name not in PROXY:
            evidence = {"status": role, "basis": "named_financial_report", "locator": source}
        elif REPORTING_SUBJECT.match(tail):
            if i and JOINT.fullmatch(text[matches[i - 1].end():subject.start()]):
                previous = matches[i - 1][0]
                if (previous in own) != (name in own):
                    role = "ambiguous"
            evidence = {"status": role, "basis": "financial_subject", "locator": source}
    if "毛利率" in metric:
        segment = segment_margin(text)
        if segment in ("ambiguous", "external"):
            return {"status": segment, "basis": "business_segment_margin", "locator": locator}
    return evidence
