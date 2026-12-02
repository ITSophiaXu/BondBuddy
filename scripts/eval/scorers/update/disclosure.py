"""Identify edits to disclosure facts that need an independent source or a reviewer."""

import re
from collections.abc import Mapping
from decimal import Decimal

from . import periods


REVIEW_LABELS = {
    "person_name": "姓名",
    "organization_name": "机构名称",
    "role": "职务或主体角色",
    "role_period": "任职或有效期间",
    "credit_rating": "评级对象、等级或展望",
    "polarity": "否定或结论方向",
    "financial_scope": "财务口径",
    "formula_expression": "计算公式的运算或结构",
}

# Equivalence is deliberately narrower than normalization for token recognition.
# In particular, legal names may use compatibility ideographs or internal spaces.
_INTRO = re.compile(r"(^|[。！？]\s*)综上(?:所述)?(?=，)")


def surface_equivalent(old, new):
    """Confirm only exact wording, surrounding layout space or a fixed discourse marker."""
    if old is None or new is None:
        return old is new

    def surface(text):
        return _INTRO.sub(r"\1综上", text.strip().replace("\r\n", "\n"))

    return old == new or surface(old) == surface(new)


def _terms(words):
    return "|".join(re.escape(word) for word in sorted(words.split(), key=lambda s: (-len(s), s)))


_PERSON_ROLES = _terms(
    "法定代表人 法人代表 实际控制人 董事会秘书 董事长 副董事长 独立董事 执行董事 非执行董事 董事 "
    "监事会主席 监事 副总经理 总经理 财务负责人 信息披露事务负责人 信息披露负责人 "
    "负责人 联系人 总会计师 注册会计师 经办律师 项目负责人 执行事务合伙人 授权代表 "
    "签字人 签署人 候选人 姓名 行长 副行长"
)
_ORG_ROLES = _terms(
    "债券受托管理人 受托管理人 联席主承销商 联合主承销商 主承销商 承销商 担保人 保证人 "
    "发行人 债务人 债权人 控股股东 债券持有人 评级机构 评估机构 审计机构 托管机构"
)
_ROLE = re.compile(rf"(?:{_PERSON_ROLES}|{_ORG_ROLES})")
_HAN = r"\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f"
_SURNAMES = (
    "王李张刘陈杨黄赵周吴徐孙胡朱高林何郭马罗梁宋郑谢韩唐冯于董萧肖程曹袁邓许傅沈曾彭吕苏卢蒋蔡贾丁魏薛"
    "叶阎余潘杜戴夏钟汪田任姜范方石姚谭廖邹熊金陆郝孔白崔康毛邱秦江史顾侯邵孟龙万段漕钱汤尹黎易常武乔"
    "贺赖龚文庞樊兰殷施陶洪翟安颜倪严牛温芦季俞章鲁葛伍韦申尤毕聂丛焦向柳邢路岳齐梅莫庄辛管祝庹冉樊"
    "包柏查闫郁邝岑佘祁戚郜虞邬涂闵戎闻邰郗佟耿奚郦骆缪滕窦鄢"
)
_NAME = rf"(?:欧阳|司马|上官|诸葛|夏侯|皇甫|[{_SURNAMES}])[{_HAN}]{{1,3}}?"
_LATIN_NAME = r"[A-ZÀ-Þ][A-Za-zÀ-ž’'.-]+(?: [A-ZÀ-Þ][A-Za-zÀ-ž’'.-]+){0,5}"
_LIST_PERSON = rf"(?:[{_HAN}]{{2,5}}?|{_LATIN_NAME})"
_KNOWN_PERSON = rf"(?:{_NAME}|{_LATIN_NAME})"
_LIST_JOIN = r"(?:、|，|,|以及|和|与|及)"
_PERSON_VALUE = re.compile(rf"(?:[{_HAN}]{{2,5}}|[{_HAN}]{{1,8}}(?:[·•][{_HAN}]{{1,8}})+|"
                           r"[A-Za-zÀ-ž][A-Za-zÀ-ž'’.-]*(?: [A-Za-zÀ-ž][A-Za-zÀ-ž'’.-]*){0,6})")
_NAME_TERMINATOR = (r"(?=$|[\s，。；、：！？,;:()（）]|先生|女士|表示|认为|披露|介绍|负责|"
                    r"签署|签字|出席|辞任|辞去|担任|出任|于|已|等人|二人|两人|共同|分别|以及|和|与|及)")
_NAME_AFTER_ROLE = re.compile(
    rf"(?:{_PERSON_ROLES})\s*(?:(?:[:：]|为|是|系|由)\s*){{0,2}}(?P<name>{_NAME}){_NAME_TERMINATOR}"
)
_NAME_AFTER_LABEL = re.compile(
    rf"(?:{_PERSON_ROLES})(?:名单|名册|姓名)?\s*(?:[:：]|为|是|系|由)\s*(?P<name>{_LIST_PERSON}){_NAME_TERMINATOR}"
)
_NEXT_LIST_PERSON = re.compile(
    rf"\s*(?:先生|女士)?\s*(?:(?:、|以及|和|与|及)\s*(?P<listed>{_LIST_PERSON})|"
    rf"[,，]\s*(?P<known>{_KNOWN_PERSON})){_NAME_TERMINATOR}"
)
_FIRST_CELL_PERSON = re.compile(rf"(?P<name>{_LIST_PERSON}){_NAME_TERMINATOR}")
_BEFORE_ROLE = (rf"(?=(?:先生|女士|(?:等人|二人|两人)?(?:共同|分别)?(?:担任|出任|辞去|获聘为|系|作为|任)"
                rf"(?:本?公司)?(?:{_PERSON_ROLES})|签署|签字|出席|共同提名))")
_NAME_BEFORE_ROLE = re.compile(rf"(?P<name>{_NAME}){_BEFORE_ROLE}")
_LIST_BEFORE_ROLE = re.compile(
    rf"(?P<names>{_KNOWN_PERSON}(?:\s*{_LIST_JOIN}\s*{_KNOWN_PERSON})+){_BEFORE_ROLE}"
)
_PERSON_LIST = rf"(?P<names>{_LIST_PERSON}(?:\s*{_LIST_JOIN}\s*{_LIST_PERSON})*)"
_PERSONNEL_ACTION = _terms("聘任 提名 任命 委任 选举 推举 推荐 委派 聘请 增补 解聘 罢免 免去")
_APPOINTED = re.compile(
    rf"(?:{_PERSONNEL_ACTION})\s*{_PERSON_LIST}"
    rf"\s*(?:先生|女士)?(?:共同|分别)?(?:为|担任|出任|任|接任|继任|的)\s*(?:本?公司)?(?:{_PERSON_ROLES})"
)
_NAMED_TOGETHER = re.compile(
    rf"(?:{_PERSON_ROLES})(?:职务)?(?:分别)?由\s*{_PERSON_LIST}\s*(?:等人|二人|两人)?(?:共同|分别)?担任"
)
_NAME_SEPARATORS = re.compile(rf"\s*{_LIST_JOIN}\s*")
_PERSON_FIELD = re.compile(rf"(?:姓名|名称或姓名|(?:{_PERSON_ROLES})(?:姓名|名称)?|"
                           r"(?:董事|监事|高管|法定代表人|自然人)(?:名单|名册|姓名))")
_ORG_FIELD = re.compile(rf"(?:(?:企业|公司|单位|机构|主体|组织|银行|交易对方|关联方|客户|供应商)(?:全称|名称|简称)|"
                        rf"(?:{_ORG_ROLES})(?:全称|名称|简称)?|(?:经办)?(?:律师事务所|会计师事务所))")
_PERIOD_FIELD = re.compile(r"任期|任职|履职|生效|有效期|任免|起止时间|(?:聘任|上任|就任|离任|卸任)(?:日期|年份|时间)")

# A suffix can occur in an actual name or in a generic subject such as “本公司”.
_ORG_SUFFIX = re.compile(_terms(
    "有限责任公司 股份有限公司 集团有限公司 有限公司 合伙企业 普通合伙 特殊普通合伙 "
    "会计师事务所 律师事务所 人民政府 管理委员会 农村信用合作联社 信用合作社 "
    "证券交易所 信用评级中心 资产评估事务所 管理局 分公司 总公司 公司 集团 基金会 银行 支行 分行"
))
_ORG_CHUNK = re.compile(rf"[{_HAN}A-Za-z0-9·&()]+$")
_ORG_LEAD = re.compile(
    rf"(?:{_ORG_ROLES}|注册名称|企业名称|公司名称)\s*(?:为|是|系|由)?|"
    r"现更名为|原名为|以下简称|委托|聘请|隶属于|投资于|担保方为|出资设立|提供给|提供方为|提供方是|"
    r"属于|保障|推进|推动|(?:^|审计|评级|信用等级|结果|项目|服务|事项|业务|债务|债券)(?:由|系|为|是)"
)
_ENGLISH_ORG = re.compile(r"(?<![a-z0-9])(?:[a-z0-9][a-z0-9’'.&-]*[ \t]+){1,8}"
                          r"(?:Co\.(?:,\s*Ltd\.?)?|Ltd\.?|Limited|Inc\.?|Corp\.?|Corporation|LL[CP]|PLC|Bank)"
                          r"(?![a-z0-9])", re.I)
_GENERIC_SUBJECTS = {"", "本", "该", "贵", "各", "子", "母", "我", "全", "本级", "全资子", "控股子", "所有子",
                     "上市", "发行人及其子", "上述", "其他", "所属", "下属", "关联", "有关", "本次", "集团"}
_ORG_VALUE = re.compile(rf"[{_HAN}A-Za-z][{_HAN}A-Za-z0-9 .&'’·()（）\-]{{0,79}}")
_LAYOUT_LABEL = re.compile(r"[\n|｜>→/]|(?:^|\s)(?:表题|表头|列名|行名|行标题|列标题|行|列)\s*[:：]")

_RATING_CUE = re.compile(r"评级|信用等级|资信等级|信用级别|信用展望")
_GRADE = re.compile(r"(?<![A-Za-z0-9])(?:[AP][-−][1-3]|F[1-3]|AAA|AA|A|BBB|BB|B|CCC|CC|C|DDD|DD|D|"
                    r"Aaa|Aa[1-3]|[AB][1-3]|Baa[1-3]|Ba[1-3]|Caa[1-3]|Ca)(?:[+\-−])?(?![A-Za-z0-9])")
_RATING_PART = re.compile(_terms(
    "主体 债项 本期债券 本次债券 本期票据 本期中期票据 本次发行人 发行人 本期证券 "
    "无评级 未评级 未予评级 不评级 未进行评级 未进行信用评级 已撤销评级 取消评级 "
    "稳定 正面 负面 待定 发展中 上调 下调 维持 撤销 投资级 投机级"
))
_RATING_VALUE_FIELD = re.compile(r"(?:(?:债项|债券|主体|发行人|长期|短期|本期债券)?(?:信用)?"
                                 r"(?:等级|级别|评级|评级结果|评级展望)|评级对象|信用展望)")
_TENURE = re.compile(_terms("现任 时任 曾任 前任 候任 在任 辞任 卸任 离任 免职 续任 代理 代行 任期届满"))
_BINARY_VALUE = re.compile(_terms("是 否 有 无 适用 不适用 有效 无效 同意 不同意 通过 未通过"))
_NEGATION = re.compile(
    r"不存在|存在|未发生|已发生|未出现|未从事|未提供|未经|未获|未能|尚未|无法|不再|不能|不得|禁止|允许|"
    r"不(?=提供|可以|应当|应予|应向|必须|要求|支付|偿还|履约|承担|享有|行使|取消|允许|授权|予以)|"
    r"不适用|不涉及|不属于|不承担|不具有|不具备|不构成|不超过|不少于|不低于|不高于|"
    r"并非|没有|无需|尚无|已无|均无|无权|有权|"
    r"[无未不非](?=偿债|担保|抵押|质押|违约|逾期|关联|负担|限制|受限|诉讼|处罚|违法|盈利|亏损|"
    r"重大|风险|能力|效力|生效|到期|兑付|评级|发生|符合|满足|同意|认可|履行)|"
    r"上升|下降|增加|减少|增长|下滑|上行|下行|盈利|亏损|扭亏|转盈|转亏|扩大|收窄|高于|低于|超过|小于|大于"
)
_OBLIGATION = re.compile(r"(?:不再|不得|不能|不|未|无权)?(?:可以|有权|应当|必须)?"
                         r"(?:提供(?:连带责任)?(?:担保|保证)|(?:要求|申请|行使)?(?:回售|赎回))")
_DISCLOSURE_VERB = _terms(
    "承担 负有 设有 设立 设定 设置 提供 存在 发生 出现 从事 涉及 属于 构成 具有 具备 "
    "支付 偿还 履约 享有 行使 取消 允许 授权 担保 抵押 质押 违约 逾期 兑付 评级 符合 满足 同意 履行"
)
_DISCLOSURE_OBJECT = _terms("连带责任 保证责任 担保责任 清偿责任 责任 担保 保证 抵押 质押 违约 诉讼 处罚")
_POLAR_PREDICATE = re.compile(
    rf"(?P<negative>不再|不得|不能|不曾|尚未|并未|从未|未曾|未能|没有|无需|无权|未|不)?"
    rf"(?P<verb>{_DISCLOSURE_VERB})(?P<object>{_DISCLOSURE_OBJECT})?"
)
_SCOPE = re.compile(_terms(
    "账面净额 账面价值 账面余额 期末余额 期初余额 发生额 余额 金额 净额 总额 "
    "合并报表 合并口径 合并范围 合并层面 母公司口径 单体口径 母公司 公司本部 "
    "合并数 母公司数 合并资产 合并财务 母公司财务 含税 不含税 税前 税后 "
    "单季度 累计 同比 环比 受限 非受限 加权平均 归母 扣非 "
    "百分比 百分点 同口径"
))
_UNIT_FIELD = re.compile(r"(?:\s*(?:金额|货币|计量)?单位\s*[:：为（(]?\s*|^\s*)"
                         r"(?:人民币)?(亿元|万元|元|%|‰|倍|美元|万元人民币)\s*[)）]?\s*$")
_WIDTH = str.maketrans({c: c - 0xfee0 for c in range(0xff01, 0xff5f)})
_TENURE_CUE = re.compile(rf"任|聘|履职|离职|免职|就职|当选|生效|失效|有效期|届满|起止时间|{_PERSONNEL_ACTION}")
_TENURE_DATE_LEFT = re.compile(
    r"(?:任期|聘期|任职|履职|上任|就任|聘任|获聘|离任|卸任|当选|生效|失效|有效期)"
    r"(?:开始|起始|终止|结束|起止|届满)?(?:期间|期限|日期|时间|日|年份)?"
    r"(?:[：:]|分别|为|是|自|从|于|至|到|始于|截至|截止至?)*$"
)
_TENURE_DATE_RIGHT = re.compile(
    rf"^(?:起|开始|起开始|至今|以来)?(?:任(?:本?公司)?(?:{_PERSON_ROLES})|起任|就任|上任|出任|担任|任职|就职|"
    r"获聘|聘任|获任命|被任命|被聘为|当选|离任|卸任|免职|辞去|辞任|履职|生效|失效|任期届满)"
)
_CLAUSE_BREAK = re.compile(r"[,，。；;！？!?\n]")
_DECIDING_BODY = r"(?:(?:本?公司|发行人)(?:董事会|监事会|股东大会|股东会)?|董事会|监事会|股东大会|股东会)"
_DECISION_DATE_LEFT = re.compile(rf"(?:^(?:于|自|在)?|{_DECIDING_BODY}(?:于|自|在)?)$")
_DATED_APPOINTMENT = re.compile(
    rf"^\s*[,，]?\s*(?:{_DECIDING_BODY})?(?:决定|决议|审议通过|通过|同意|批准)?(?:{_PERSONNEL_ACTION}|生效|失效)"
)
_TERM_RANGE_JOIN = re.compile(r"(?:起|开始)?[,，]?(?:至|到|直至|—|–|－|-|~)")
_TERM_LENGTH = re.compile(r"(?:任期|聘期|有效期)(?:为期|为|均为|是)?([0-9零〇一二两三四五六七八九十百]+(?:年|个月|月|天|日))")
_SCALAR_DATE = re.compile(r"[\d年月日号度季期半前后上下第一二三四末初底./:（）()\s\-—–~至今起止、到]+")
_BARE_YEAR = re.compile(r"(?<!\d)[12]\d{3}(?:[-./]\d{1,2}){0,2}(?!\d)")
_TENURE_MARKER = re.compile(r"(?:—|－|-|/|至今|未到期|不适用|【(?:X|待人工确认|待确认|待补充)】)?")
_SENTENCE_END = re.compile(r"[。；;！？!?\n]+")
_MATH_PREFIX = re.compile(r"=|(?:计算结果|计算式|公式|算式|表达式)\s*(?:(?:如下(?:所示)?|为|是|等于|[:：])\s*)+")
_MATH_OPERATOR = re.compile(r"[-+*/^_√×÷−]")
_MATH_GLYPHS = str.maketrans({"×": "*", "÷": "/", "−": "-"})
_BARE_MATH = re.compile(r"[A-Za-z0-9.\s+*/^√_%()\[\]-]+")
_MATH_TOKEN = re.compile(rf"(?P<number>\d+(?:\.\d+)?|\.\d+)|[A-Za-z][A-Za-z0-9]*|[{_HAN}]+|[+*/^_√%()\[\]-]")
_REPORT_YEARS = re.compile(r"[12]\d{3}[-/][12]\d{3}(?:年度?)?")


def _labels(context):
    # Word's section and table caption may name the issuer while the actual value
    # sits in a person's name column. Prefer the local field labels for that cell.
    fields = []
    for line in context.splitlines():
        match = re.match(r"^(列标题|行标题|前置标签|后置标签|岗位)[:：](.+)$", line.strip())
        if match:
            fields.append(match[2].strip())
    return fields or [s.strip(" \t:：") for s in _LAYOUT_LABEL.split(context)]


def _person_names(raw, text, labels):
    def roster(first):
        span = first.span("name")
        yield span
        while member := _NEXT_LIST_PERSON.match(text, span[1]):
            span = member.span(member.lastgroup)
            yield span

    names = {m.span("name") for m in _NAME_BEFORE_ROLE.finditer(text)}
    for pattern in (_NAME_AFTER_ROLE, _NAME_AFTER_LABEL):
        for match in pattern.finditer(text):
            names.update(roster(match))
    for pattern in (_APPOINTED, _NAMED_TOGETHER, _LIST_BEFORE_ROLE):
        for match in pattern.finditer(text):
            start, end = match.span("names")
            for separator in _NAME_SEPARATORS.finditer(text, start, end):
                names.add((start, separator.start()))
                start = separator.end()
            names.add((start, end))
    person_field = any(_PERSON_FIELD.fullmatch(label) for label in labels)
    if person_field and not _ROLE.fullmatch(text) and (first := _FIRST_CELL_PERSON.match(text)):
        members = list(roster(first))
        if members[-1][1] == len(text):
            names.update(members)
    if not names and _PERSON_VALUE.fullmatch(text) and not _ROLE.fullmatch(text):
        if person_field or re.fullmatch(_NAME, text):
            names.add((0, len(text)))
    return tuple(raw[start:end] for start, end in sorted(names))


def _registered_names(entities):
    if isinstance(entities, Mapping):
        names = [entities.get("issuer"), *entities.get("issuer_aliases", ()), *entities.get("related_allowed", ()),
                 *entities.get("foreign_entities", ())]
    else:
        names = [entities] if isinstance(entities, str) else (entities or ())
    return sorted({name for name in names if isinstance(name, str) and name and name not in
                   {"公司", "本公司", "发行人", "集团", "本集团", "本行"}})


def _organizations(raw, text, labels, registered):
    spans = {m.span() for m in _ENGLISH_ORG.finditer(text)}
    previous_end = 0
    for suffix in _ORG_SUFFIX.finditer(text):
        # A legal designator does not incorporate the preceding clause or role label.
        chunk = _ORG_CHUNK.search(text, max(previous_end, suffix.start() - 70), suffix.start())
        prefix = chunk[0] if chunk else ""
        if previous_end and chunk and chunk.start() == previous_end:
            prefix = re.sub(r"^(?:以及|或|和|与|及)", "", prefix)
        if prefix.count("(") != prefix.count(")"):
            prefix = re.split(r"[()]", prefix)[-1]
        prefix = _ORG_LEAD.split(prefix)[-1]
        if prefix not in _GENERIC_SUBJECTS:
            spans.add((suffix.start() - len(prefix), suffix.end()))
        previous_end = suffix.end()
    org_field = any(_ORG_FIELD.fullmatch(label) for label in labels)
    person_field = any(_PERSON_FIELD.fullmatch(label) for label in labels)
    if org_field and not person_field and _ORG_VALUE.fullmatch(text):
        spans.add((0, len(text)))
    for name in registered:
        start = raw.find(name)
        while start >= 0:
            spans.add((start, start + len(name)))
            start = raw.find(name, start + len(name))
    return tuple(raw[start:end] for start, end in sorted(spans))


def _ratings(text, labels):
    field = any(_RATING_CUE.search(label) for label in labels)
    result = []
    for sentence in _SENTENCE_END.split(text):
        grades = _GRADE.findall(sentence)
        if (field or _RATING_CUE.search(sentence) or
                (grades and re.search(r"债项|债券|主体", sentence)) or
                (len(sentence.strip()) > 1 and _GRADE.fullmatch(sentence.strip()))):
            result.extend(grades)
            result.extend(m[0] for m in _RATING_PART.finditer(sentence))
            # A bare rating disclosure may state the object but omit the grade.
            if _RATING_CUE.search(sentence):
                result.append("rating_disclosure")
    if any(_RATING_VALUE_FIELD.fullmatch(label) for label in labels) and re.fullmatch(
            rf"[{_HAN}A-Za-z0-9+\-−]{{1,12}}", text) and not re.search(r"如下|情况|说明", text):
        result.append(text)
    return tuple(result)


def _tenure_dates(text, labels):
    """Bind the date span to the adjoining tenure predicate, or to a labelled scalar field."""
    field = any(_PERIOD_FIELD.search(label) for label in labels)
    if not (field or _TENURE_CUE.search(text)) or not re.search(r"[0-9０-９]", text):
        return []
    folded = text.translate(_WIDTH)
    entries = periods.scan_periods(text)
    if field and _SCALAR_DATE.fullmatch(folded.strip()):
        if entries:
            return entries
        if re.fullmatch(r"\s*\d{1,3}\s*", folded) and any(
                re.search(r"(?:任期|有效期).*?[（(](?:年|月|天|日)[）)]", label) for label in labels):
            return [{"start": len(text)-len(text.lstrip()), "end": len(text.rstrip()), "period": None, "raw": text.strip()}]
        # A personnel-table cell may print just the year or a year/month.
        return [{"start": m.start(), "end": m.end(), "raw": m[0], "period": None}
                for m in _BARE_YEAR.finditer(folded)]
    bound = []
    for i, entry in enumerate(entries):
        start, end = entry["start"], entry["end"]
        left_edge = entries[i-1]["end"] if i else 0
        right_edge = entries[i+1]["start"] if i+1 < len(entries) else len(folded)
        before = _CLAUSE_BREAK.split(folded[max(left_edge, start-48):start])[-1]
        after = _CLAUSE_BREAK.split(folded[end:min(end+48, right_edge)], maxsplit=1)[0]
        explicit_next = (_DECISION_DATE_LEFT.search("".join(before.split()))
                         and not entry["raw"].startswith(("截至", "截止"))
                         and _DATED_APPOINTMENT.match(folded[end:right_edge]))
        # A spaced or punctuated range can produce two scanner entries. An
        # explicit range connector carries the already bound tenure to its end.
        continues_term = (i > 0 and bool(bound) and bound[-1] is entries[i-1]
                          and _TERM_RANGE_JOIN.fullmatch("".join(folded[left_edge:start].split())))
        if (_TENURE_DATE_LEFT.search("".join(before.split())) or _TENURE_DATE_RIGHT.match("".join(after.split()))
                or explicit_next or continues_term):
            bound.append(entry)
    return bound


def tenure_date_spans(text, context=""):
    """Original half-open character offsets of dates describing a tenure or effective period."""
    if not (_TENURE_CUE.search(text) or _PERIOD_FIELD.search(context)):
        return set()
    return {(entry["start"], entry["end"]) for entry in _tenure_dates(text, _labels(context))}


def _block_location(locator):
    return tuple(locator.get(k) for k in ("part", "paragraph", "table", "row", "cell"))


def unverified_tenure_slots(comparison):
    """Find numeric observations of an appointment date already owned by the disclosure review."""
    from .align import slot_key

    fields = {}
    for block in comparison.get("text_blocks", ()):
        for side in ("old", "new"):
            locator = block.get(side + "_locator")
            text = block.get(side)
            if locator is None or text is None:
                continue
            context = block.get(side + "_context", block.get("context", ""))
            spans = tenure_date_spans(text, context)
            if spans:
                fields[side, _block_location(locator)] = text, spans
            elif ("cell" in locator and _TENURE_MARKER.fullmatch(text.strip())
                  and any(_PERIOD_FIELD.search(label) for label in _labels(context))):
                fields[side, _block_location(locator)] = text, {(len(text) - len(text.lstrip()), len(text.rstrip()))}

    def owns(row, side):
        locator = row.get(side + "_locator") or {}
        field = fields.get((side, _block_location(locator)))
        if field is None:
            return False
        text, spans = field
        if "start" in locator:
            return any(a <= locator["start"] and locator["end"] <= b for a, b in spans)
        if row["kind"] == "period_expr":
            # Cell observations have a cell address and a date ordinal, without character offsets.
            ordinal = row["anchor"]["ordinal"] - 1
            dates = periods.scan_periods(text)
            if ordinal < len(dates):
                part = dates[ordinal]
                return (part["start"], part["end"]) in spans
            return False
        # A bare year can alternatively have been parsed as a numeric table cell.
        return (len(text) - len(text.lstrip()), len(text.rstrip())) in spans

    excluded = set()
    classified = comparison.get("period_alignment") == "separate_tenure"
    for row in comparison["observations"]:
        if row["kind"] not in {"period_expr", "narrative_number", "table_cell"}:
            continue
        if row["kind"] == "period_expr" and (classified or "tenure_period" in row):
            if row.get("tenure_period"):
                excluded.add(slot_key(row["dimension"], row["kind"], row["anchor"]))
            continue
        present = [side for side in ("old", "new") if row.get(side) is not None]
        if present and all(owns(row, side) for side in present):
            excluded.add(slot_key(row["dimension"], row["kind"], row["anchor"]))
    return excluded


def _effective_dates(text, labels):
    result = [m[0] for m in _TENURE.finditer(text)] if (
        any(_PERIOD_FIELD.search(label) for label in labels) or _ROLE.search(text) or _PERIOD_FIELD.search(text)) else []
    result.extend(_TERM_LENGTH.findall(text))
    for entry in _tenure_dates(text, labels):
        date = entry["period"]
        result.append((date.get("start"), date["end"]) if date else entry["raw"])
    return tuple(result)


def _polarity(text):
    if _BINARY_VALUE.fullmatch(text):
        return [text]
    signals = [*_NEGATION.findall(text), *_OBLIGATION.findall(text)]
    # Keep the negated occurrence even when the paragraph repeats the same verb
    # for different parties. Prose outside this predicate cannot change its value.
    occurrences = {}
    for action in _POLAR_PREDICATE.finditer(text):
        verb = action["verb"]
        occurrences[verb] = occurrences.get(verb, 0) + 1
        if action["negative"]:
            signals.append((verb, occurrences[verb], action["object"]))
    return signals


def _formula_expressions(text):
    """Compare explicit mathematical notation without interpreting it as proof of the formula."""
    if not _MATH_OPERATOR.search(text):
        return []
    expressions = []
    for clause in _CLAUSE_BREAK.split(text):
        prefix = _MATH_PREFIX.search(clause)
        expr = (clause[prefix.end():] if prefix else clause).strip().rstrip(".").translate(_MATH_GLYPHS)
        if not prefix and not (_BARE_MATH.fullmatch(expr) and re.search(r"[A-Za-z√]", expr)):
            continue
        expr = "".join(expr.split()).replace("**", "^")
        if not _MATH_OPERATOR.search(expr) or _GRADE.fullmatch(expr):
            continue
        if _SCALAR_DATE.fullmatch(expr) and (_BARE_YEAR.fullmatch(expr) or _REPORT_YEARS.fullmatch(expr)
                                             or periods.scan_periods(expr)):
            continue
        tokens = list(_MATH_TOKEN.finditer(expr))
        if tokens and "".join(m[0] for m in tokens) == expr:
            expressions.append(tuple(Decimal(m[0]) if m.lastgroup == "number" else m[0] for m in tokens))
    return expressions


def _signals(raw, labels, registered):
    # This lookup fold keeps source offsets, and identity comparisons use the original spelling.
    text = raw.translate(_WIDTH)
    scopes = [m[0] for m in _SCOPE.finditer(text)]
    if unit := _UNIT_FIELD.search(text):
        scopes.append(unit[1])
    return {
        "person_name": _person_names(raw, text, labels),
        "organization_name": _organizations(raw, text, labels, registered),
        "role": _ROLE.findall(text),
        "role_period": _effective_dates(text, labels),
        "credit_rating": _ratings(text, labels),
        "polarity": _polarity(text),
        "financial_scope": scopes,
        "formula_expression": _formula_expressions(text),
    }


def review_reasons(old, new, context="", entities=()):
    """Return candidate fact types in stable order. No signal establishes truth or equivalence."""
    if surface_equivalent(old, new):
        return []
    labels = _labels(context or "")
    registered = _registered_names(entities)
    before = _signals((old or "").strip(), labels, registered)
    after = _signals((new or "").strip(), labels, registered)
    return [key for key in REVIEW_LABELS if before[key] != after[key]]
