"""Financial occurrences frozen from the baseline before model editing.

Only Word/Excel literals are used. Matches require entity, scope, period and
account identity. The source inventory, not the model's edits, owns coverage.
This module is copied into the direct workspace with word_patch.py.
"""
from __future__ import annotations
from functools import lru_cache
import calendar
import copy
import hashlib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zipfile import ZipFile

try:
    from .word_patch import q, xml, paragraph_text, serialized, Patcher
except ImportError:
    from word_patch import q, xml, paragraph_text, serialized, Patcher

VERSION = "financial-occurrences-v1"
SCALES = {"元": Decimal(1), "万元": Decimal(10000), "亿元": Decimal(100000000), "%": Decimal(1), "倍": Decimal(1), "元/股": Decimal(1)}
NUM = re.compile(r"[-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?")
DATE = re.compile(r"(20\d{2})年(?:(?:(\d{1,2})\s*[-—–至]\s*)?(\d{1,2})月(?:(\d{1,2})日|末)?|度|末|(?=[、，,和及]))")
ALIASES = {
    "资产合计":"资产总计", "总资产":"资产总计", "资产总额":"资产总计",
    "流动资产":"流动资产合计","非流动资产":"非流动资产合计","流动负债":"流动负债合计","非流动负债":"非流动负债合计",
    "融资租赁款":"融资租赁","融资租赁总余额":"融资租赁余额",
    "股本":"实收资本",
    "总负债":"负债合计", "负债总额":"负债合计", "负债总计":"负债合计",
    "净资产":"所有者权益合计", "所有者权益":"所有者权益合计",
    "所有者权益或股东权益合计":"所有者权益合计", "股东权益合计":"所有者权益合计",
    "所有者权益总计":"所有者权益合计", "所有者权益或股东权益总计":"所有者权益合计",
    "吸收投资所收到的现金":"吸收投资收到的现金",
    "收到的其他与筹资活动有关的现金":"收到其他与筹资活动有关的现金",
    "支付的其他与筹资活动有关的现金":"支付其他与筹资活动有关的现金",
    "经营活动现金流量净额":"经营活动产生的现金流量净额",
    "经营性现金流量净额":"经营活动产生的现金流量净额",
    "归母净利润":"归属于母公司所有者的净利润",
    "归属母公司所有者的净利润":"归属于母公司所有者的净利润",
    "归属于母公司股东的净利润":"归属于母公司所有者的净利润",
    "归属于母公司所有者权益合计":"归属于母公司所有者权益合计",
    "其他综合收益税后净额":"其他综合收益的税后净额",
    "不能重分类进损益的其他综合收益":"不能重分类进损益的其他综合收益",
    "机械设备":"机器设备", "毛利润":"营业毛利润", "毛利率":"营业毛利率",
    "主营业务收入":"主营业务收入", "主营业务成本":"主营业务成本",
    "其他业务收入":"其他业务收入", "其他业务成本":"其他业务成本", "期间费用":"期间费用", "一年到期的非流动负债":"一年内到期的非流动负债", "一年内到期非流动负债":"一年内到期的非流动负债", "一年到期非流动负债":"一年内到期的非流动负债",
    "房屋及建筑物":"房屋建筑物", "房屋建筑物":"房屋建筑物",
    "库存商品产成品":"库存商品", "固定资产折旧油气资产折耗生产性生物资产折旧":"折旧",
    "固定资产折旧":"折旧", "无形资产摊销":"无形资产摊销", "长期待摊费用摊销":"长期待摊费用摊销",
    "利息费用":"利息支出", "计入财务费用的利息支出":"利息支出",
    "EBITDA利息倍数":"EBITDA利息保障倍数",
    "应付债券占非流动负债的比例":"应付债券占非流动负债比例",
}
CORE = {"资产总计", "负债合计", "所有者权益合计", "净利润",
        "经营活动产生的现金流量净额", "营业外支出", "递延收益", "销售费用", "管理费用",
        "财务费用", "投资收益", "归属于母公司所有者的净利润", "应付债券", "营业收入",
        "资产负债率", "流动比率", "速动比率", "营业毛利率", "EBITDA利息保障倍数",
        "营业总收入", "营业总成本", "EBITDA", "全部债务", "债务资本比率"}
PRIMARY_ACCOUNTS = CORE | {
    "递延所得税负债", "递延所得税资产", "其他综合收益的税后净额",
    "不能重分类进损益的其他综合收益", "将重分类进损益的其他综合收益", "综合收益总额",
    "流动资产合计", "非流动资产合计", "流动负债合计", "非流动负债合计",
    "货币资金", "交易性金融资产", "应收账款", "应收票据", "预付款项", "其他应收款",
    "存货", "合同资产", "其他流动资产", "长期股权投资", "其他权益工具投资",
    "投资性房地产", "固定资产", "在建工程", "无形资产", "长期待摊费用", "其他非流动资产",
    "短期借款", "应付票据", "应付账款", "预收款项", "合同负债", "应付职工薪酬",
    "应交税费", "其他应付款", "一年内到期的非流动负债", "其他流动负债",
    "长期借款", "长期应付款", "租赁负债", "预计负债", "其他非流动负债",
    "实收资本", "资本公积", "其他综合收益", "专项储备", "盈余公积", "未分配利润",
    "营业利润", "利润总额", "税金及附加", "营业成本", "其他收益", "信用减值损失",
    "资产减值损失", "公允价值变动收益", "营业外收入", "所得税费用", "少数股东损益",
    "持续经营净利润", "终止经营净利润", "使用权资产", "开发支出", "商誉", "研发费用", "营业毛利润", "期间费用"}
DEFAULT_FORMULAS={"资产负债率":"负债合计/资产总计*100",
                  "流动比率":"流动资产合计/流动负债合计",
                  "应付债券占非流动负债比例":"应付债券/非流动负债合计*100"}
FLOW = {"净利润", "营业收入", "营业总收入", "营业总成本", "营业成本", "利润总额", "营业利润",
        "经营活动产生的现金流量净额", "营业外支出", "销售费用", "管理费用", "财务费用",
        "投资收益", "归属于母公司所有者的净利润", "其他综合收益的税后净额", "综合收益总额",
        "折旧", "无形资产摊销", "长期待摊费用摊销", "利息支出", "EBITDA", "营业毛利率",
        "EBITDA利息保障倍数", "研发费用", "营业毛利润", "期间费用"}
FLOW |= {"其他收益","营业外收入","营业外支出","主营业务收入","主营业务成本","其他业务收入","其他业务成本","所得税费用","少数股东损益","持续经营净利润","终止经营净利润"}
RATIOS = {"资产负债率", "流动比率", "速动比率", "营业毛利率", "债务资本比率",
          "EBITDA利息保障倍数", "应付债券占非流动负债比例"}

def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))

@lru_cache(maxsize=4096)
def account(text):
    value = compact(text)
    value = re.sub(r"^(?:[一二三四五六七八九十]+[、.]|\(?[一二三四五六七八九十]+\)|\(?\d+\)?[、.]|其中[:：]?|加[:：]|减[:：]|△)+", "", value)
    value = value.lstrip("*#")
    value = value.replace("所收到的现金","收到的现金").replace("所支付的现金","支付的现金")
    value = re.sub(r"^(收到|支付)的其他与",r"\1其他与",value)
    value = re.sub(r"\(或股本\)", "", value)
    value = re.sub(r"\([^)]*(?:亏损|损失|收益以|净亏损|股东权益|%|倍|亿元|万元|元)[^)]*\)", "", value)
    value = re.sub(r"\(或股东权益\)", "或股东权益", value)
    value = re.sub(r"[，,、:：]", "", value).strip("()")
    return ALIASES.get(value, value)

def decimal(text):
    value = compact(text).replace(",", "").replace("−", "-").replace("－", "-")
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None

def periods(text):
    result = []
    for m in DATE.finditer(str(text)):
        month = int(m[3] or 12)
        if not 1 <= month <= 12:
            continue
        day = int(m[4] or calendar.monthrange(int(m[1]), month)[1])
        if not 1 <= day <= calendar.monthrange(int(m[1]), month)[1]:
            continue
        end = f"{m[1]}-{month:02d}-{day:02d}"
        stop=m.end()
        while stop<len(str(text)) and str(text)[stop]=="末" and str(text)[stop-1]=="末":stop+=1
        result.append({"end": end, "start": f"{m[1]}-{int(m[2] or 1):02d}-01" if m[2] else None,
                       "raw": str(text)[m.start():stop], "span": [m.start(),stop],"role":date_role(str(text),m.start(),stop)})
    return result


def date_role(text, start, end):
    before=text[max(0,start-24):start];after=text[end:end+24]
    if re.match(r"(?:的)?(?:审计报告|审计财务报告|财务报告|财务报表附注|年度报告)",after):return "report_year"
    if re.search(r"(?:签发|签订|批准|设立|成立|召开|注册登记)(?:日期)?(?:为|于|在)?$",before) or re.match(r"(?:正式)?(?:成立|设立|签发|签订|召开|注册登记)",after):return "historical_event"
    return "data_period"

def scope(text):
    c = compact(text)
    if "母公司" in c and "合并" not in c:
        return "parent"
    if "合并" in c and "母公司" not in c:
        return "consolidated"
    return None

def unit(text):
    c = compact(text)
    matches = list(re.finditer(r"(?:金额单位(?:为)?|单位)[:：]?(?:为)?(?:人民币)?(亿元|万元|元)", c))
    return matches[-1][1] if matches else None

@lru_cache(maxsize=4096)
def family(text):
    c = compact(text)
    if "备考" in c or re.search(r"假设.*(?:发行|本期|债券|募集资金)",c):
        return "proforma"
    if "资产负债表" in c:
        return "balance"
    if "利润表" in c and "补充" not in c:
        return "income"
    if "现金流量表" in c and not re.search(r"补充|调节", c):
        return "cash"
    if "主要财务指标" in c:
        return "metrics"
    if "偿债能力" in c:
        return "solvency"
    if "非流动负债" in c and "结构" in c:
        return "noncurrent_composition"
    if "固定资产" in c:
        return "固定资产"
    if "无形资产" in c:
        return "无形资产"
    if "存货" in c:
        return "存货"
    for dt in reversed(periods(c)):c=c[:dt["span"][0]]+c[dt["span"][1]:]
    return "analysis:" + re.sub(r"表\d+(?:[—-]\d+)+[:：]?|最近[一二三四两\d]+年及一期|相关报告期|发行人|单位.*", "", c)[-80:]

REPORT_RELATIVE=re.compile(r"最近[一二三四两0-9]+年(?:及一期)?|近[一二三四两0-9]+年(?:及一期)?|报告期内")
REPORT_SERIES=re.compile(r"(?:20\d{2}年(?:度|末|(?:\d{1,2}[-—–]\d{1,2}|\d{1,2})月末?)(?:[、，,及和]\s*)?){2,}")

def clause_span(text,offset):
    lower=max(text.rfind(ch,0,offset) for ch in "。；;")+1
    upper=min([v+1 for ch in "。；;" if (v:=text.find(ch,offset))>=0]+[len(text)])
    return lower,upper

@lru_cache(maxsize=4096)
def financial_heading(text):
    c=compact(text)
    return len(c)<110 and "。" not in c and bool(re.search(
        r"财务(?:数据|状况|指标|分析|会计信息)|主要.{0,8}财务|偿债能力|盈利能力|资产结构|负债结构|现金流量分析|营业收入(?:及|和|与).*营业成本",c))


def aggregate_account(table):
    """A whole-account total, not ageing/gross balances or a restricted subset."""
    title=compact(table.get("title", ""))
    if "账龄" in title and "应付账款" not in title:return None
    if re.search(r"前[五十大0-9]|受限|账面余额|账面原值|账面净值|原价|折旧|减值|有息|期限|占比",title):return None
    return caption_account(title)


def segment_name(text):
    return re.sub(r"(?:板块|业务)$", "", re.sub(r"小计$", "", account(text)))


def explicit_currency(text):
    codes={code for pattern,code in [(r"人民币|RMB|CNY","CNY"),(r"美元|美金|USD","USD"),(r"港元|港币|HKD","HKD"),
          (r"欧元|EUR","EUR"),(r"日元|JPY","JPY"),(r"英镑|GBP","GBP")] if re.search(pattern,text,re.I)}
    return next(iter(codes)) if len(codes)==1 else "unresolved" if codes else None


def fact_basis(table, label, key, column=""):
    """Semantic qualifiers, shared by source, target and write protection.

    Technical parser families are not accounting concepts. Missing identity is
    never permission to select another known subset or measurement basis.
    """
    title=compact(table.get("title",""));text=title+" "+compact(label)+" "+compact(column)
    measure="reported"
    if "账面余额" in text or re.search(r"按性质|款项性质|性质分类",text) and caption_account(title) in {"其他应收款","应收账款"}:measure="gross"
    if re.search(r"净额|账面价值|账面净值",text) or measure=="reported" and key in {"其他应收款","应收账款","固定资产","无形资产"}:measure="net"
    if re.search(r"原价|原值",column or label) or key.endswith("/原价"):measure="original"
    elif re.search(r"累计.*摊销|累计折旧",column or label) or key.endswith("/累计摊销"):measure="accumulated"
    elif re.search(r"坏账准备|减值准备",column or label):measure="allowance"
    if "账面余额" in column:measure="gross"
    elif re.search(r"坏账准备|减值准备",column):measure="allowance"
    elif re.search(r"累计.*摊销|累计折旧",column):measure="accumulated"
    elif re.search(r"原价|原值",column):measure="original"
    elif re.search(r"净额|账面价值|账面净值",column):measure="net"
    extent="whole";qualifiers=[]
    ranked=re.search(r"前([0-9一二三四五六七八九十两]+)(?:名|大)",text)
    if ranked:extent="ranked_subset";qualifiers=[["rank_limit",ranked[1]]]
    elif "不含专项" in text or "不包括专项" in text:extent="excluding_special"
    elif "含专项" in text or "包括专项" in text:extent="including_special"
    elif re.search(r"有息|计息",text):extent="interest_bearing"
    elif re.search(r"受限|受到限制",text):extent="restricted"
    elif "融资租赁" in text:extent="finance_lease"
    elif re.search(r"关联方|关联交易|交易对手",title):extent="counterparty"
    parent=key.rsplit("/",1)[0] if "/" in key else (caption_account(title) or "") if key not in PRIMARY_ACCOUNTS and not re.search(r"合计|总计",label) else ""
    maturity="current_portion" if "一年内到期" in text+key+parent else "noncurrent" if "长期" in text+key+parent else "unclassified"
    currency=explicit_currency(column) or explicit_currency(label) or explicit_currency(title) or table.get("currency") or "CNY"
    return {"measure":measure,"range":extent,"parent":parent,"maturity":maturity,"qualifiers":qualifiers,"currency":currency,
            "role":"total" if key in PRIMARY_ACCOUNTS or re.search(r"合计|总计",label) else "component"}


def same_basis(left, right):
    if left is None or right is None:return False
    # Missing counterparty names cannot prove that two rows describe the same
    # fact. Keep qualifiers JSON-native so persisted plans compare identically.
    if any(value=="unresolved" for basis in (left,right) for _,value in basis.get("qualifiers",[])):return False
    if any(basis.get("currency")=="unresolved" for basis in (left,right)):return False
    return all(left.get(k)==right.get(k) for k in ("measure","range","parent","role","maturity","qualifiers","currency"))


@lru_cache(maxsize=4096)
def caption_account(title):
    labels={a for a in PRIMARY_ACCOUNTS|set(ALIASES) if a in compact(title) and ALIASES.get(a,a) in PRIMARY_ACCOUNTS and ALIASES.get(a,a) not in RATIOS}
    labels={a for a in labels if not any(a!=b and a in b for b in labels)}
    names={ALIASES.get(a,a) for a in labels}
    return next(iter(names)) if len(names)==1 else None


def value_state(text):
    raw=compact(text)
    number=decimal(text)
    return "zero" if number==0 else "value" if number is not None else "blank" if not raw else "dash" if raw in {"-","—","–"} else "unparsed"


def canonical_concept(key):
    prefix,separator,remainder=key.partition("/")
    return remainder if separator and (prefix in {"balance","income","cash"} or prefix.startswith("analysis:")) else key


def table_layout(node):
    rows = []
    for ri, row in enumerate(node.findall(q("tr"))):
        if row.find(q("trPr") + "/" + q("del")) is not None:
            continue
        cells = []; logical = 0
        for ci, cell in enumerate(row.findall(q("tc"))):
            span = cell.find(q("tcPr") + "/" + q("gridSpan"))
            width = int(span.get(q("val"), "1")) if span is not None else 1
            merge = cell.find(q("tcPr") + "/" + q("vMerge"))
            cells.append({"row": ri, "cell": ci, "col": logical, "span": width,
                          "vmerge": merge.get(q("val"), "continue") if merge is not None else None,
                          "text": "\n".join(paragraph_text(p) for p in cell.findall(q("p")))})
            logical += width
        rows.append(cells)
    return rows

def heading_rank(node, text):
    """Scope sections outlive table captions, but end at a peer heading."""
    props=node.find(q("pPr"))
    outline=props.find(q("outlineLvl")) if props is not None else None
    if outline is not None:
        value=outline.get(q("val"),"")
        if value.isdigit() and int(value)<9:return int(value)+1
    style=props.find(q("pStyle")) if props is not None else None
    style_name=style.get(q("val"),"") if style is not None else ""
    match=re.fullmatch(r"(?:Heading|标题)([1-9])",style_name,re.I)
    if match:return int(match[1])
    c=compact(text)
    if re.match(r"第[一二三四五六七八九十]+[章节]",c):return 1
    if re.match(r"[一二三四五六七八九十]+[、.]",c):return 2
    if re.match(r"[（(][一二三四五六七八九十]+[）)]",c):return 3
    if re.match(r"[0-9]+[、.]",c):return 4
    return None


def layout_document(body, headers="", issuer="", table_rows=None):
    """Called on the already parsed XML during indexing/acceptance."""
    blocks = []; preceding = []; current_scope = None; current_unit = None; external = False; section = "front"
    section_scope=None; section_rank=None;prior_table=None;heading_path=[];current_currency=None
    for bi, node in enumerate(body):
        if node.tag == q("p"):
            text = paragraph_text(node)
            if text.strip():
                heading_level=heading_rank(node,text) if len(text)<150 and "。" not in text else None
                if heading_level is not None:
                    key=text
                    for dt in reversed(periods(key)):key=key[:dt["span"][0]]+key[dt["span"][1]:]
                    key=caption_account(key) or account(key)
                    heading_path=[entry for entry in heading_path if entry[0]<heading_level]+[(heading_level,key)]
                rank=heading_rank(node,text) if section_scope is not None else None
                if rank is not None and section_scope is not None and section_rank is not None and rank<=section_rank:
                    section_scope=None;section_rank=None;current_scope=None
                if unit(text):current_unit=unit(text)
                if len(text)<150 and "。" not in text and explicit_currency(text):current_currency=explicit_currency(text)
                if re.match(r"第[一二三四五六七八九十]+[章节]", compact(text)):
                    current_scope = None;section_scope=None;section_rank=None
                    section = compact(text)
                    external = "增信" in text or "担保人" in text
                if compact(text) in {"重大事项提示", "风险提示及说明", "释义"}:
                    section = compact(text)
                if len(text) < 150 and "。" not in text and scope(text):
                    current_scope = scope(text)
                    if financial_heading(text) and not re.search(r"资产负债表|利润表|现金流量表",text):
                        section_scope=current_scope
                        section_rank=rank if rank is not None else heading_rank(node,text)
                elif financial_heading(text):
                    current_scope = section_scope
                preceding = (preceding + [text])[-8:]
            blocks.append({"kind": "p", "block": bi, "text": text,
                           "scope": current_scope, "external": external, "section": section,
                           "paragraph_id":node.get("{http://schemas.microsoft.com/office/word/2010/wordml}paraId"),
                           "heading_path":[key for _,key in heading_path],
                           "deleted_text":"".join(n.text or "" for n in node.iter(q("delText")))})
        elif node.tag == q("tbl"):
            title = next((s for s in reversed(preceding) if len(s) < 110 and "。" not in s and
                          (re.search(r"表\d+|^表[:：]|资产负债表|利润表|现金流量|固定资产|在建工程|无形资产|存货|负债结构|财务指标|偿债能力|长期待摊|应收|应付|预付|货币资金|递延|税费|借款|营业收入|营业成本|管理费用|财务费用|投资收益|实收资本|资本公积|盈余公积", s) or caption_account(s))), "")
            rows=table_rows.get(node) if table_rows is not None else None
            if rows is None:rows=table_layout(node)
            leading=" ".join(c["text"] for row in rows[:5] for c in row)
            if unit(leading):current_unit=unit(leading)
            context = " ".join(preceding[-5:]) + " " + headers
            table_scope=scope(title) or section_scope or ("consolidated" if "发行人" in title else current_scope)
            continued=bool(not title and prior_table and prior_table["section"]==section and
                           all(re.fullmatch(r"(?:续表|续上表|单位[:：]?.*)",compact(s)) for s in preceding) and
                           (any("续" in s for s in preceding) or not any(periods(c["text"]) for r in rows[:2] for c in r)))
            if continued:
                title=prior_table["title"];table_scope=prior_table.get("scope")
            table={"kind": "t", "block": bi, "title": title, "context": context,
                           "family": family(title), "unit":current_unit, "scope": table_scope,"currency":current_currency,
                           "external": external, "section":section, "rows": rows,
                           "scope_evidence":"explicit" if scope(title) else "section" if section_scope else "issuer_caption" if "发行人" in title else "context"}
            if continued:
                table["continuation_of"]=prior_table["block"]
                table["_continuation_columns"]=numeric_columns(prior_table,default_scope=table_scope,default_unit=current_unit)[0]
                table["_inherited_measure_section"]=prior_table.get("_inherited_measure_section","")
                for row in prior_table["rows"]:
                    label=row[0]["text"] if row else ""
                    if re.search(r"原价.*合计|原值.*合计",label):table["_inherited_measure_section"]="原价"
                    elif re.search(r"累计.*摊销|摊销.*合计|折旧合计",label):table["_inherited_measure_section"]="累计摊销"
                    elif re.search(r"账面价值|账面净值",label):table["_inherited_measure_section"]="book"
            blocks.append(table);prior_table=table
            preceding=[]  # A preceding table caption must not identify a later table.
    return blocks

def numeric_columns(table, default_period=None, default_scope=None, default_unit=None):
    cols = {}; header_rows = 0; started = False
    for row in table["rows"]:
        if not row:
            continue
        # Only consecutive header rows, not arbitrary later rows containing dates.
        if started and account(row[0]["text"]) not in {"项目", "金额", "比例", "占比", "指标", "科目", "类别", ""} and (any(decimal(c["text"]) is not None for c in row) or account(row[0]["text"]) in PRIMARY_ACCOUNTS or len(row)>1 and all(compact(c["text"]) in {"","-","—","–"} for c in row[1:])):
            break
        if not started and not any(periods(c["text"]) or re.search(r"本期|本年|期末|年初|上期|期初", c["text"]) for c in row):
            if header_rows>=12 or any(decimal(c["text"]) is not None for c in row[1:]):break
            header_rows+=1;continue
        started=True
        for cell in row:
            p = periods(cell["text"])
            for col in range(cell["col"], cell["col"] + cell["span"]):
                dest = cols.setdefault(col, {})
                if p and len({x["end"] for x in p}) == 1 and len({x["start"] for x in p if x["start"]})<=1:
                    dest["period"] = p[0]["end"]
                    dest["start"] = next((x["start"] for x in p if x["start"]),None)
                elif default_period:
                    c = re.sub(r"[-—](?:母公司|合并)$","",compact(cell["text"]))
                    if re.search(r"年初|期初", c):
                        dest["period"] = f"{int(default_period[:4])-1}-12-31"
                    elif re.search(r"上期|上年", c):
                        dest["period"] = str(int(default_period[:4])-1) + default_period[4:]
                    elif re.fullmatch(r"本期(?:金额|余额|数|发生额)?(?:[:：/](?:收入|成本))?|本年(?:金额|发生额)?|期末(?:余额|账面价值)?", c):
                        dest["period"] = default_period
                concept=re.search(r"(?:本期|本年|上期|上年|期末|期初).*?[:：/](收入|成本)$",compact(cell["text"]))
                if concept:dest["concept"]="营业"+concept[1]
                elif col>0 and compact(cell["text"]) in {"收入","成本","营业收入","营业成本"}:dest["concept"]="营业"+compact(cell["text"]).removeprefix("营业")
                s = scope(cell["text"])
                if compact(cell["text"])=="公司" and any(compact(c["text"])=="合并" for r in table["rows"][:3] for c in r):
                    s="parent"
                if s:
                    dest["scope"] = s
                if re.search(r"占比|比例|比重|%", cell["text"]):
                    dest["unit"] = "%"
                elif compact(cell["text"]) == "金额":
                    dest["unit"] = default_unit
        header_rows += 1
    if not cols and table.get("_continuation_columns"):
        inherited=table["_continuation_columns"]
        width=max((c["col"]+c["span"] for r in table["rows"] for c in r),default=0)
        if width==max(inherited,default=-1)+1:
            return copy.deepcopy(inherited),0
    return {col: {**v, "scope": v.get("scope") or table.get("scope") or default_scope,
                   "unit": v.get("unit") or default_unit}
            for col, v in cols.items() if v.get("period")}, header_rows

def transposed_book_fields(table, default_period, default_scope, default_unit):
    if not default_period or not default_unit or table["family"] not in {"固定资产","无形资产","存货"}:
        return []
    header=table["rows"][0] if table["rows"] else []
    result=[]
    for row in table["rows"][1:]:
        if not row:continue
        label=compact(row[0]["text"])
        if "账面价值" not in label or not re.search(r"期末|年初|期初",label):continue
        p=f"{int(default_period[:4])-1}-12-31" if re.search(r"年初|期初",label) else default_period
        for cell in row[1:]:
            h=next((x for x in header if x["col"]==cell["col"]),None)
            if h is None:continue
            name=account(h["text"]);value=decimal(cell["text"])
            if not name or name in {"项目","类别"}:continue
            key=table["family"] if name=="合计" else table["family"]+"/"+name
            result.append({**cell,"period":p,"scope":table.get("scope") or default_scope,
                           "unit":default_unit,"account":key,"label":h["text"],
                           "value":str(value*SCALES[default_unit]) if value is not None else None,
                           "precision":2})
    return result

def fields(table, default_period=None, default_scope=None, default_unit=None, source=False):
    cols, count = numeric_columns(table, default_period, default_scope, default_unit)
    values = []
    if source and not cols:
        return transposed_book_fields(table,default_period,default_scope,default_unit)
    section = table.get("_inherited_measure_section","");parent_account=None
    headers=defaultdict(list)
    for row in table["rows"][:count]:
        for cell in row:
            for col in range(cell["col"],cell["col"]+cell["span"]):headers[col].append(compact(cell["text"]))
    account_column=next((col for col,labels in headers.items() if col not in cols and any(re.fullmatch(r"会计科目|科目|项目|明细项目|类别|性质",label) for label in labels)),0)
    qualifier_columns={col:("business" if any(re.search(r"业务板块|项目名称",label) for label in labels) else "counterparty")
        for col,labels in headers.items() if col!=account_column and any(re.search(r"主体|单位名称|交易对手|关联方名称|客户名称|供应商名称|债权人|债务人|公司名称|业务板块|项目名称",label) for label in labels)}
    inherited_labels={}
    aggregate=aggregate_account(table)
    split_payable = any(row and account(row[0]["text"])=="专项应付款" for row in table["rows"])
    for row in table["rows"][count:]:
        if not row:
            continue
        label_cell=next((cell for cell in row if cell["col"]==account_column),row[0])
        label=label_cell["text"]
        if not compact(label) and label_cell.get("vmerge")=="continue":label=inherited_labels.get(account_column,"")
        elif compact(label):inherited_labels[account_column]=label
        a = account(label)
        qualifiers=[]
        for col,role in qualifier_columns.items():
            cell=next((cell for cell in row if cell["col"]==col),None)
            if cell is None:continue
            value=compact(cell["text"])
            if not value and cell.get("vmerge")=="continue":value=inherited_labels.get(col,"")
            elif value:inherited_labels[col]=value
            qualifiers.append([role,value or "unresolved"])
        if a in PRIMARY_ACCOUNTS and not compact(label).startswith("其中"):parent_account=a
        if source:
            if a in {"项目","科目","类别"} and any(periods(c["text"]) or re.search(r"本期|上期|期末|期初",c["text"]) for c in row[1:]):
                current,used=numeric_columns({**table,"rows":table["rows"][table["rows"].index(row):]},
                                            default_period,default_scope,default_unit)
                if current!=cols:
                    table["_unresolved_sections"]=True;break
                continue
            joined=" ".join(c["text"] for c in row)
            if (unit(joined) and unit(joined)!=default_unit) or (re.search(r"资产负债表|利润表|现金流量表",joined) and family(joined)!=table["family"]):
                table["_unresolved_sections"]=True;break
        if re.search(r"原价.*合计|原值.*合计|累计.*摊销|摊销.*合计|账面净值|折旧合计|减值准备.*合计|账面价值", label):
            section = ("原价" if re.search(r"原价|原值",label) else "累计摊销" if re.search(r"累计.*摊销|摊销.*合计|折旧合计",label)
                       else "减值准备" if "减值准备" in label else "折旧后净值" if "账面净值" in label else "book")
        cat = table["family"] if table["family"] in {"固定资产", "无形资产", "存货"} else None

        if not a or a in {"项目", "金额", "比例", "占比", "类别"} or decimal(label) is not None or compact(label).endswith((":", "：")):
            continue
        for cell in row[1:]:
            if cell["col"] in qualifier_columns or cell["col"]==account_column:continue
            col = cols.get(cell["col"])
            if not col or not col.get("scope") or not col.get("unit"):
                continue
            col=dict(col)
            row_unit=re.search(r"\((亿元|万元|元)\)",compact(label))
            if row_unit:col["unit"]=row_unit[1]
            if "%" in label:col["unit"]="%"
            elif "倍" in label or a in {"流动比率","速动比率","EBITDA利息保障倍数"}:col["unit"]="倍"
            elif a in RATIOS:col["unit"]="%"
            elif "每股" in label:col["unit"]="元/股"
            value = decimal(cell["text"])
            key = (cat + "/" + a) if cat and a!="合计" else cat or (aggregate if a=="合计" and aggregate else a)
            if cat and ("合计" in a or "账面价值" in label):
                key = cat
            if cat in {"固定资产","无形资产"} and section and section!="book":
                key += "/" + section
            if split_payable:
                key = "长期应付款/明细/" + a if a!="合计" else "长期应付款"
            if (source or table["family"] in {"balance","income","cash"}) and key not in PRIMARY_ACCOUNTS and not cat and not split_payable and a not in {"折旧","无形资产摊销","长期待摊费用摊销","利息支出"}:
                key = table["family"] + "/" + a
            if source and (re.search(r"受限原因|受到限制|受限资产",table.get("context","")+" "+" ".join(c["text"] for row in table["rows"][:2] for c in row))):key="restricted/"+key
            if source and table["family"]=="balance" and parent_account in {"存货","固定资产","无形资产"} and a!=parent_account and (compact(label).startswith("其中") or len(label)-len(label.lstrip())>=4):key=parent_account+"/"+a
            if col.get("concept"):
                key="segment/"+segment_name(a)+"/"+col["concept"]
            key=canonical_concept(key)
            if a in {"合计","总计"} and not aggregate and not cat and caption_account(table.get("title","")):
                key=caption_account(table["title"])
            header=" ".join(c["text"] for r in table["rows"][:count] for c in r if c["col"]<=cell["col"]<c["col"]+c["span"])
            basis=fact_basis(table,label,key,header);basis["qualifiers"]=sorted(basis["qualifiers"]+qualifiers)
            values.append({**cell, **col, "account": key, "label": label,"basis":basis,"statement_use":table["family"],
                           "value": str(value * SCALES[col["unit"]]) if value is not None else None,"value_state":value_state(cell["text"]),
                           "precision": max(0, -value.as_tuple().exponent) if value is not None else 2})
    return values


def unlocated_financial_cells(table, located, measure):
    """Keep candidate money/ratio cells in the denominator when their column
    period or basis could not be resolved. Sequence and area columns are not money."""
    used={(f["row"],f["cell"]) for f in located}
    _,headers=numeric_columns(table,default_scope=table.get("scope"),default_unit=measure)
    headers=max(headers,1)
    for row in table["rows"][headers:]:
        if not row:continue
        a=account(row[0]["text"])
        for c in row[1:]:
            if (c["row"],c["cell"]) in used:continue
            if decimal(c["text"]) is None and not (table["family"] in {"balance","income","cash","metrics","solvency"}
                and a in PRIMARY_ACCOUNTS and compact(c["text"]) in {"","-","—","–"}
                and not compact(row[0]["text"]).endswith((":", "："))):continue
            heading=" ".join(h["text"] for r in table["rows"][:headers] for h in r
                             if h["col"]<=c["col"]<h["col"]+h["span"])
            if re.search(r"附注|行次|序号|面积|平方米|㎡|数量",heading):continue
            if not measure and not re.search(r"金额|余额|账面价值|占比|比例|利率|%",heading) and a not in PRIMARY_ACCOUNTS:continue
            yield {"id":f"unlocated:{table['block']}:{c['row']}:{c['cell']}","kind":"unlocated",
                   "account":a if a and decimal(a) is None else table["title"],"scope":table.get("scope"),"period":None,"expected":None,
                   "action":"uncovered","reason":"financial_column_period_or_basis_unresolved"}


def source_facts(layouts, data):
    issuer = data.get("target", {}).get("issuer_name", "")
    facts = defaultdict(list); unresolved = []; segment_tables=[]
    for layout in layouts:
        if not layout.get("financial"):
            continue
        layout["_financial_value_states"]=[]
        extracted=0
        joined = " ".join(b.get("text", "") for b in layout["blocks"] if b["kind"] == "p")
        report_head=layout.get("headers","")+" "+joined[:2000]+" "+" ".join(c["text"] for b in layout["blocks"][:12] if b["kind"]=="t" for row in b["rows"][:5] for c in row)
        if issuer and compact(issuer) not in compact(report_head):
            unresolved.append(layout["file"] + ":issuer_unconfirmed"); continue
        # A report heading/header defines its period, not company history dates.
        heading = layout.get("headers", "") + " " + " ".join(b.get("text", "") for b in layout["blocks"][:12]
                  if b["kind"] == "p" and (re.match(r"^(?:截至|截止)?20\d{2}年",compact(b.get("text","")))
                  or ("财务" in b.get("text","") and len(b.get("text",""))<80)))
        dp = periods(heading)
        ends = set(p["end"] for p in dp)
        default_period = next(iter(ends)) if len(ends) == 1 else None
        default_start = next((p["start"] for p in dp if p["end"]==default_period and p["start"]),None)
        default_unit = unit(joined)
        ds = scope(heading) or ("consolidated" if "合并财务报表范围" in joined[:20000] else None)
        prior_statement=None
        for table in (b for b in layout["blocks"] if b["kind"] == "t"):
            if table.get("external") or table["family"]=="proforma" or re.search(r"子公司|参股公司|担保人",table["title"]):continue
            if issuer and issuer not in compact(table["title"]) and "发行人" not in table["title"] and re.search(r"[\u4e00-\u9fff]{2,}(?:有限责任公司|有限公司|股份公司)",table["title"]):continue
            leading=" ".join(c["text"] for row in table["rows"][:5] for c in row)
            table=dict(table)
            if re.search(r"资产负债表|利润表|现金流量表",leading):
                table["family"]=family(leading);table["scope"]=scope(leading) or table.get("scope")
            elif not table["title"] and prior_statement:
                table["family"]=prior_statement
            prior_statement=table["family"] if table["family"] in {"balance","income","cash"} else None
            u = unit(leading) or unit(table["context"]) or table.get("unit") or default_unit
            local_periods=periods(table["context"]+" "+leading)
            local_ends={p["end"] for p in local_periods}
            table_period=default_period or (next(iter(local_ends)) if len(local_ends)==1 else None)
            table_start=next((p["start"] for p in local_periods if p["end"]==table_period and p["start"]),None) or default_start
            source_fields=fields(table, table_period, ds, u, True)
            segment_columns,_=numeric_columns(table,table_period,ds or "unresolved",u)
            if any(c.get("concept") for c in segment_columns.values()):
                segment_fields=fields(table,table_period,ds or "unresolved",u,True)
                segment_tables.append((layout,table,segment_fields,table_start))
                source_fields=[f for f in source_fields if not f["account"].startswith("segment/")]
            if table.get("_unresolved_sections"):unresolved.append(layout["file"]+":financial_statement_sections_unresolved")
            names={f["account"] for f in source_fields}
            income_prefix=set()
            for row in table["rows"]:
                if not row:continue
                label=account(row[0]["text"])
                if label in {"营业成本","营业总成本"}:break
                income_prefix.add(label)
            is_main=(table["family"]=="balance" and bool(names & {"资产总计","负债合计"})) or (table["family"]=="income" and "净利润" in names and bool(names & {"营业收入","营业总收入"})) or (table["family"]=="cash" and "经营活动产生的现金流量净额" in names)
            for f in source_fields:
                if f["value"] is None or f["unit"] == "%" or not f.get("scope"):
                    if f["value"] is None:
                        layout.setdefault("_financial_value_states",[]).append({"source":layout["file"],"account":f["account"],"period":f["period"],"state":f["value_state"],"text":f["text"],"block":table["block"],"row":f["row"],"cell":f["cell"]})
                    continue
                priority = 100 if is_main else 80 if f["account"] in {"折旧","无形资产摊销","长期待摊费用摊销"} and re.search(r"现金流量.*补充|净利润调节",table["title"]+table["context"]) else 50
                key = (f["scope"], f["period"], f["account"])
                if layout.get("sheet"):
                    from openpyxl.utils import get_column_letter
                    from urllib.parse import quote
                    location=f"xlsx/{quote(layout['sheet'],safe='')}/{get_column_letter(f['cell']+1)}{f['row']+1}"
                else:location=f"docx/t/{table['block']}/{f['row']}/{f['cell']}"
                extracted+=1
                facts[key].append({"value": f["value"], "priority": priority, "source": layout["file"],"basis":f["basis"],"entity":issuer,"value_state":f["value_state"],
                                   "family": table["family"],"disclosure_account":caption_account(table.get("title","")),"main_statement":is_main,
                                   "reported_topline":table["family"]=="income" and f["account"]=="营业收入" and bool(re.match(r"^一[、.]",compact(f["label"]))) and not (income_prefix & {"营业总收入","已赚保费","手续费及佣金收入","利息收入"}),
                                   "quantum":str(SCALES[f["unit"]]*Decimal(1).scaleb(-f["precision"])),
                                   "start":(f.get("start") or (f["period"][:4]+table_start[4:] if table_start and table_period and f["period"][4:]==table_period[4:] else f["period"][:4]+"-01-01")) if f["account"] in FLOW or table["family"] in {"income","cash"} or caption_account(table.get("title","")) in FLOW else None, "order":f["row"], "table_context":layout.get("sheet",str(table["block"])), "location": location})
        if not extracted:unresolved.append(layout["file"]+":financial_facts_unavailable")
    # Attach unscoped business notes only when both reported revenue and cost
    # totals corroborate the same explicitly scoped main statement. Never use
    # an inherited parent heading, or a matching individual amount, as proof.
    for layout,table,fs,start in segment_tables:
        recovered=not fs;resolved_periods=set();added_records=[]
        if not fs:
            # A note's "本期" has no literal date. Corroborate its displayed
            # totals with an explicitly dated main statement in this same file.
            possible=sorted({pe for (sc,pe,a),rs in facts.items() if a in {"营业收入","营业总收入","营业成本"}
                             and any(r.get("family")=="income" and r["source"]==layout["file"] for r in rs)})
            fs=[f for pe in possible for f in fields(table,pe,"unresolved",table.get("unit"),True)]
        periods_in_table=sorted({f["period"] for f in fs})
        for pe in periods_in_table:
            totals={f["account"].rsplit("/",1)[-1]:f for f in fs if f["period"]==pe
                    and f["account"].split("/")[1] in {"合计","总计"} and f["value"] is not None}
            if set(totals)!={"营业收入","营业成本"}:continue
            corroborated=[]
            for sc in ("consolidated","parent"):
                income=[r for a in ("营业收入","营业总收入") for r in facts.get((sc,pe,a),[]) if r.get("family")=="income"]
                costs=[r for r in facts.get((sc,pe,"营业成本"),[]) if r.get("family")=="income"]
                step=SCALES[totals["营业收入"]["unit"]]*Decimal(1).scaleb(-totals["营业收入"]["precision"])
                agrees=lambda rs,f: any((Decimal(r["value"])/step).quantize(Decimal(1),rounding=ROUND_HALF_UP)==(Decimal(f["value"])/step).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in rs if r["source"]==layout["file"])
                if agrees(income,totals["营业收入"]) and agrees(costs,totals["营业成本"]):corroborated.append(sc)
            if len(corroborated)!=1:
                unresolved.append(layout["file"]+":segment_scope_unresolved");continue
            sc=corroborated[0]
            main_starts={r.get("start") for r in facts.get((sc,pe,"营业收入"),[])+facts.get((sc,pe,"营业总收入"),[]) if r["source"]==layout["file"] and r.get("start")}
            if len(main_starts)!=1:
                unresolved.append(layout["file"]+":segment_start_unresolved");continue
            resolved_periods.add(pe)
            if table.get("scope_evidence")=="explicit" and table.get("scope") not in {None,sc}:
                unresolved.append(layout["file"]+":segment_scope_conflict");continue
            for f in fs:
                if f["period"]!=pe or f["value"] is None or not f["account"].startswith("segment/"):continue
                added_records.append((sc,pe,f["account"]))
                facts[(sc,pe,f["account"])].append({"value":f["value"],"priority":50,"source":layout["file"],
                    "family":"segment","start":start or next(iter(main_starts)),"basis":f["basis"],"entity":issuer,
                    "location":f"docx/t/{table['block']}/{f['row']}/{f['cell']}","scope_evidence":"main_statement_totals"})
        if recovered and len(resolved_periods)>1:
            prefix=f"docx/t/{table['block']}/"
            for key in set(added_records):
                facts[key]=[r for r in facts[key] if not (r["source"]==layout["file"] and r["location"].startswith(prefix))]
                if not facts[key]:facts.pop(key)
            unresolved.append(layout["file"]+":segment_period_ambiguous")
    return facts, unresolved


def unique_fact(facts, key):
    records = facts.get(tuple(key[:3]), [])
    if len(key)>5 and key[5] is not None:
        records=[r for r in records if same_basis(r.get("basis"),key[5])]
    elif len({json.dumps(r.get("basis"),sort_keys=True) for r in records})>1:
        return None  # Known distinct meanings are not a numerical conflict.
    expected_start=key[3] if len(key)>3 else key[1][:4]+"-01-01" if key[2] in FLOW and key[1] else None
    if expected_start:
        records=[r for r in records if r.get("start") in {None,expected_start}]
    if not records:
        return None
    quantum=max(Decimal(r.get("quantum",".01")) for r in records)
    if len({(Decimal(r["value"])/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in records}) != 1:
        return None
    records=[r for r in records if r["priority"]==max(x["priority"] for x in records)]
    return records[0]

def formula_fact(facts, key, formulas, seen=None):
    found=unique_fact(facts,key)
    if found:return found
    if facts.get(tuple(key[:3])):return None  # Conflicting literals must never be bypassed by a formula.
    if key[2]=="融资租赁余额":
        target_basis=key[5] if len(key)>5 else None
        permitted=target_basis is None or target_basis.get("range")=="finance_lease" and target_basis.get("maturity")=="unclassified"
        composite=compose_maturity_facts(facts,key[0],key[1],"融资租赁") if permitted else None
        if composite:return composite
    s,p,a=key[:3];seen=set(seen or ())
    if a in seen:return None
    seen.add(a)
    if a.startswith("segment/") and a.rsplit("/",1)[-1] in {"营业毛利润","营业毛利率"}:
        prefix=a.rsplit("/",1)[0]
        revenue=unique_fact(facts,(s,p,prefix+"/营业收入",key[3] if len(key)>3 else p[:4]+"-01-01"))
        cost=unique_fact(facts,(s,p,prefix+"/营业成本",key[3] if len(key)>3 else p[:4]+"-01-01"))
        if not revenue or not cost:return None
        income=Decimal(revenue["value"]);value=income-Decimal(cost["value"])
        if a.endswith("营业毛利率"):
            if not income:return None
            value=value/income*100
        return {"value":str(value),"source":"project_formula","priority":50,
                "location":revenue["location"]+";"+cost["location"],"start":revenue.get("start"),
                "segment_calculation":{"revenue":prefix+"/营业收入","cost":prefix+"/营业成本","margin":a.endswith("营业毛利率")}}
    expression=None
    for text in formulas:
        normalized=compact(text).replace("＝","=")
        if "=" not in normalized:continue
        lhs,rhs=normalized.split("=",1)
        lhs=lhs.split(",")[0].split("，")[0]
        if account(lhs)==a:
            expression=(text,rhs.rstrip("。；;"));break
    if expression is None and a in DEFAULT_FORMULAS:expression=(a+"="+DEFAULT_FORMULAS[a],DEFAULT_FORMULAS[a])
    if expression is None:return None
    text,rhs=expression
    rhs=rhs.replace("×","*").replace("÷","/").replace("－","-").replace("−","-")
    explicit_percent=bool(re.search(r"\*100%?",rhs))
    rhs=rhs.replace("%","")
    names={};pieces=[];dependencies=[]
    for token in re.split(r"([+*/()\-])",rhs):
        if not token:continue
        if token in "+-*/()":pieces.append(token);continue
        if decimal(token) is not None:pieces.append(token);continue
        name=account(token)
        if name=="息税折旧摊销前利润":name="EBITDA"
        # Display aliases for standard total lines, never total-revenue aliases.
        name={"流动资产":"流动资产合计","流动负债":"流动负债合计"}.get(name,name)
        dependency_key=(s,p,name,key[3]) if len(key)>3 and name in FLOW else (s,p,name)
        f=formula_fact(facts,dependency_key,formulas,seen)
        if f is None:return None
        dependencies.append(list(dependency_key))
        identifier=f"v{len(names)}";names[identifier]=Decimal(f["value"]);pieces.append(identifier)
    try:
        import ast
        tree=ast.parse("".join(pieces),mode="eval")
        def calc(n):
            if isinstance(n,ast.Expression):return calc(n.body)
            if isinstance(n,ast.Name):return names[n.id]
            if isinstance(n,ast.Constant) and isinstance(n.value,(int,float)):return Decimal(str(n.value))
            if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)):
                return calc(n.operand) if isinstance(n.op,ast.UAdd) else -calc(n.operand)
            if isinstance(n,ast.BinOp):
                left,right=calc(n.left),calc(n.right)
                if isinstance(n.op,ast.Add):return left+right
                if isinstance(n.op,ast.Sub):return left-right
                if isinstance(n.op,ast.Mult):return left*right
                if isinstance(n.op,ast.Div):return left/right
            raise ValueError("unsupported_project_formula")
        value=calc(tree)
        if (a in RATIOS or len(key)>4 and key[4]=="%") and a not in {"流动比率","速动比率","EBITDA利息保障倍数"} and not explicit_percent:value*=100
        return {"value":str(value),"priority":100,"source":"project_formula","location":text,"dependencies":dependencies,"formula_account":a}
    except (ValueError,KeyError,SyntaxError,ZeroDivisionError,InvalidOperation):
        return None


def calculate_relation(operator, values):
    numbers=[Decimal(str(v)) for v in values]
    if not numbers:return None
    if operator=="sum":return sum(numbers,Decimal(0))
    if len(numbers)!=2:return None
    current,base=numbers
    if operator=="difference":return current-base
    if operator=="decrease":return base-current
    if operator in {"growth","decline"}:
        if base<=0:return None
        return (current-base)/base*100 if operator=="growth" else (base-current)/base*100
    if operator=="share":return current/base*100 if base>0 else None
    return None



def partial_formula_fact(facts, key, formulas, seen=None):
    """A disclosed-component estimate, never a zero-filled complete formula.

    Only additive inventories and a share of that same inventory in its capital
    base have a useful partial interpretation. Missing divisors, differences,
    conflicts and unsupported identities do not get estimates.
    """
    sc, period, concept = key[:3]
    seen = set(seen or ())
    if concept in seen or facts.get((sc, period, concept)):
        return None
    seen.add(concept)
    expression = None
    for definition in formulas:
        normalized = compact(definition).replace("＝", "=")
        if "=" in normalized and account(normalized.split("=", 1)[0]) == concept:
            expression = normalized.split("=", 1)[1].rstrip("。；;")
            break
    if expression is None:
        return None
    expression = expression.replace("×", "*").replace("÷", "/").replace("%", "")
    basis = key[5] if len(key) > 5 else None
    if basis and (basis.get("range") != "whole" or basis.get("currency") == "unresolved"):
        return None
    currency = basis.get("currency", "CNY") if basis else "CNY"

    def operand(name):
        result = formula_fact(facts, (sc, period, name), formulas)
        if result is None:
            return None
        identity = result.get("basis", {})
        statement_line = result.get("main_statement") and not identity.get("parent")
        if identity and (identity.get("range") != "whole" or identity.get("role") != "total" and not statement_line
                         or identity.get("currency", "CNY") != currency):
            return None
        # Complete project formulas retain their own recursively checked inputs.
        if result.get("source") == "project_formula" and not result.get("dependencies"):
            return None
        return {name: value for name, value in result.items() if name not in {"scope", "period", "account"}}

    measure = key[4] if len(key) > 4 else None
    tokens = expression.split("+")
    if measure in {None, "元", "万元", "亿元"} and len(tokens) > 1 and all(re.fullmatch(r"[^+*/()\-]+", token) and decimal(token) is None for token in tokens):
        names = [account(token) for token in tokens]
        if len(set(names)) != len(names):
            return None
        known, missing = [], []
        for name in names:
            if name in seen:
                return None
            value = operand(name)
            if value is not None:
                known.append({"account": name, "value": value["value"], "evidence": value})
            elif facts.get((sc, period, name)):
                return None  # Conflict or incompatible evidence is not an omitted member.
            else:
                missing.append(name)
        if not known or not missing:
            return None
        return {"value": str(sum(Decimal(item["value"]) for item in known)),
                "definition": expression, "known": known, "missing": sorted(missing),
                "coverage": "disclosed_components_only", "operator": "partial_sum"}

    ratio = re.fullmatch(r"([^+*/()]+)/(?:\()([^+*/()]+)\+([^+*/()]+)\)(?:\*100)?", expression)
    if ratio and (measure == "%" or measure is None and concept in RATIOS):
        numerator, first, second = [account(name) for name in ratio.groups()]
        if numerator not in {first, second} or first == second:
            return None
        other = second if numerator == first else first
        partial = partial_formula_fact(facts, (sc, period, numerator, None, "元", basis), formulas, seen)
        denominator = operand(other)
        if partial is None or denominator is None:
            return None
        amount, capital = Decimal(partial["value"]), Decimal(denominator["value"])
        if amount < 0 or capital <= 0:
            return None
        return {"value": str(amount / (amount + capital) * 100), "definition": expression,
                "known": [{"account": numerator, "partial": partial},
                          {"account": other, "value": denominator["value"], "evidence": denominator}],
                "missing": partial["missing"], "coverage": "disclosed_components_only",
                "operator": "partial_capital_share"}
    return None


def partial_formula_text(position):
    estimate = position["partial_calculation"]
    return (display(estimate["value"], position["unit"], position["precision"])
            + "（仅按已取数项目测算；待核：" + "、".join(estimate["missing"]) + "）")


def derived_fact(facts, operator, dependencies, formulas=None):
    """All operands carry their own period, scope and complete semantic basis."""
    records=[formula_fact(facts,tuple(dep),formulas) if formulas else unique_fact(facts,tuple(dep)) for dep in dependencies]
    if not records or any(r is None for r in records):return None
    scopes={d[0] for d in dependencies}
    bases=[d[5] if len(d)>5 else r.get("basis") for d,r in zip(dependencies,records)]
    if len(scopes)!=1:return None
    if operator in {"difference","decrease","growth","decline"} and any(not same_basis(bases[0],b) for b in bases[1:]):return None
    if operator=="sum" and (len({json.dumps(d,sort_keys=True) for d in dependencies})!=len(dependencies) or len({d[1] for d in dependencies})!=1):return None
    value=calculate_relation(operator,[r["value"] for r in records])
    if value is None:return None
    return {"value":str(value),"source":"verified_derivation","priority":100,
            "location":";".join(r.get("location","") for r in records),
                "calculation":{"operator":operator,"dependencies":[list(d) for d in dependencies]}}


def compose_maturity_facts(facts, sc, period, business):
    """Only explicitly identified long-term/current portions are nonoverlapping."""
    parts=defaultdict(list)
    for (scope_id,end,concept),records in facts.items():
        if scope_id!=sc or end!=period or account(concept.split("/")[-1])!=business:continue
        for record in records:
            basis=record.get("basis") or {};maturity=basis.get("maturity")
            if basis.get("range")!="finance_lease" or maturity not in {"noncurrent","current_portion"}:continue
            dependency=(sc,period,concept,None,"元",basis)
            if unique_fact(facts,dependency) is not None:parts[maturity].append(dependency)
    for maturity in list(parts):
        unique={json.dumps(dep,sort_keys=True):dep for dep in parts[maturity]};parts[maturity]=list(unique.values())
    if set(parts)!={"noncurrent","current_portion"} or any(len(values)!=1 for values in parts.values()):return None
    dependencies=[parts[maturity][0] for maturity in ("noncurrent","current_portion")]
    first,second=[dep[5] for dep in dependencies]
    if first.get("measure")!=second.get("measure"):return None
    result=derived_fact(facts,"sum",dependencies)
    if result:result["composition_business"]=business
    return result


def narrative_change(facts, account_name, measure, prior, suffix, wanted, declared, basis, sc):
    if not wanted or not re.search(r"增加|减少|增长|下降|上升|增幅|降幅",suffix):return None
    observed=[dt for dt in periods(prior) if dt["role"]=="data_period" and not re.search(r"(?:较|比)$",prior[max(0,dt["span"][0]-2):dt["span"][0]])]
    if not observed or declared and observed[0]["end"]!=max(declared):return None
    latest=wanted[0]
    comparison=re.search(r"(?:较|比)(上年末|年初|上年同期|期初|20\d{2}年(?:\d{1,2}月末?|末|度))",prior)
    if not comparison:return None
    token=comparison[1]
    if token in {"上年末","年初","期初"}:base=str(int(latest[:4])-1)+"-12-31"
    elif token=="上年同期":base=str(int(latest[:4])-1)+latest[4:]
    else:
        dates=periods(token)
        if len(dates)!=1:return None
        base=dates[0]["end"]
    if base==latest:return None
    decreasing=bool(re.search(r"减少|下降|降幅",suffix))
    operator=("decline" if decreasing else "growth") if measure=="%" else "decrease" if decreasing else "difference"
    start=latest[:4]+"-01-01" if account_name in FLOW else None
    dependencies=[(sc,p,account_name,p[:4]+"-01-01" if start else None,"元",basis) for p in (latest,base)]
    value=derived_fact(facts,operator,dependencies)
    return (value,operator,latest,base) if value else None

def prose_amounts(text):
    """Include shared trailing units, without treating report dates as money."""
    ds=[p["span"] for p in periods(text)]
    result=[]
    for m in NUM.finditer(text):
        if any(a<=m.start()<b for a,b in ds):continue
        tail=text[m.end():]
        immediate=re.match(r"\s*(亿元|万元|元|%|倍)",tail)
        shared=immediate or re.match(r"(?:\s*[、，,]\s*"+NUM.pattern+r")*\s*(亿元|万元|元|%|倍)",tail)
        if not shared:continue
        measure=shared.groups()[-1]
        result.append({"span":[m.start(),m.end()+immediate.end() if immediate else m.end()],
                       "value":decimal(m[0]),"unit":measure,"unit_suffix":bool(immediate),
                       "literal":text[m.start():m.end()+immediate.end() if immediate else m.end()]})
    return result

def period_text(end, flow=False, start=None):
    y,m,d=int(end[:4]),int(end[5:7]),int(end[8:10])
    if d!=calendar.monthrange(y,m)[1]:
        return f"{y}年{m}月{d}日"
    first=int(start[5:7]) if start else 1
    return f"{y}年度" if flow and m==12 and first==1 else f"{y}年{first}—{m}月" if flow else f"{y}年末" if m==12 else f"{y}年{m}月末"


def replace_text(node, old, new, patcher, author):
    if old==new:return
    if paragraph_text(node)!=old:raise ValueError("financial_target_changed")
    # Patch a detached copy so an unsupported run cannot damage other fixes.
    original=copy.deepcopy(node)
    wrappers=[n for n in original.iter() if n.tag in {q("ins"),q("del"),q("moveFrom"),q("moveTo")}]
    if wrappers:
        if any(n.get(q("author"))!=author for n in wrappers):
            raise ValueError("financial_revision_author_ambiguous")
        from .check import resolve_revisions
        resolve_revisions(original,False,author)
    patcher.patch(original,paragraph_text(original),new)
    node.getparent().replace(node,original)


def try_replace(node, old, new, patcher, author):
    # Collapse only an immediately repeated 'as of' qualifier, never an entire
    # period vector or equal dates attached to different facts.
    new=re.sub(r"(截至20\d{2}年(?:\d{1,2}月末|末))[，,](?:截至)?([^，,。；;]+)[，,]",
               lambda m:m[1]+"，" if m[2]==m[1].removeprefix("截至") else m[0],new)
    if old==new:return False
    try:
        replace_text(node,old,new,patcher,author)
        return True
    except (ValueError,IndexError,TypeError):
        return False


def requested_periods(data):
    details = data.get("target", {}).get("details") or {}
    ps = details.get("target_reporting_periods") or []
    return sorted({p["end"] for p in ps if isinstance(p, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(p.get("end","")))}, reverse=True)

def build_plan(data, layouts):
    baseline = next((l for l in layouts if l["file"] == data.get("baseline_path")), None)
    if baseline is None:
        return {"version":VERSION,"input_hash":data.get("input_hash"),"positions":[],"unresolved":["baseline_missing"]}
    baseline_material=next((m for m in data.get("materials",[]) if m.get("path")==data.get("baseline_path")),{})
    if (baseline_material.get("source_information") or {}).get("relation") in {"parent","subsidiary","similar_business"}:
        return {"version":VERSION,"input_hash":data.get("input_hash"),"baseline_sha256":data.get("baseline_sha256"),
                "positions":[],"tables":[],"source_facts":[],"unresolved":["reference_issuer_financial_inventory_unconfirmed"]}
    issuer=compact(data.get("target",{}).get("issuer_name", ""))
    own_aliases={"发行人","公司","本公司",issuer};foreign_aliases=set()
    for block in baseline["blocks"]:
        if block["kind"]!="t" or "释义" not in str(block.get("section","")):continue
        for row in block["rows"]:
            if len(row)<2:continue
            meaning=compact(" ".join(c["text"] for c in row[1:]))
            aliases={compact(a) for a in re.split(r"[、，,/]|或",row[0]["text"]) if 2<=len(compact(a))<=40}
            if issuer and issuer in meaning:own_aliases.update(aliases)
            elif re.search(r"有限公司|有限责任公司|股份公司",meaning):foreign_aliases.update(aliases-own_aliases)
    actor_rx=re.compile("|".join(re.escape(a) for a in sorted((own_aliases|foreign_aliases)-{""},key=len,reverse=True)))
    facts, unresolved = source_facts(layouts, data)
    # A main statement's explicitly numbered revenue total can be represented
    # by the prospectus total-revenue row. This is a schema-bound transformation,
    # never a global alias between ordinary and total operating revenue.
    total_scopes=set()
    for b in baseline["blocks"]:
        if b["kind"]=="t" and b["family"]=="income" and not b["external"] and (
            "发行人" in b["title"] or data.get("target",{}).get("issuer_name","__none__") in b["title"]
            or ("财务" in b.get("section","") and not re.search(r"子公司|参股|担保人|[\u4e00-\u9fff]{2,}有限公司",b["title"]))):
            if any(row and account(row[0]["text"])=="营业总收入" for row in b["rows"]):
                total_scopes.add(b.get("scope") or "consolidated")
    for key,records in list(facts.items()):
        s,p,a=key
        if a=="营业收入" and s in total_scopes and not facts.get((s,p,"营业总收入")) and records and all(r.get("reported_topline") for r in records):
            facts[(s,p,"营业总收入")]=[{**r,"mapping":"explicit_main_statement_revenue_total","original_label":"营业收入"} for r in records]
            del facts[key]  # Do not reuse this total for a narrower component row.
    indexed={l["file"] for l in layouts if l.get("financial")}
    unresolved.extend("financial_source_unindexed:"+m["path"] for m in data.get("materials",[])
                      if m.get("role") in {"audit","financial","interimFinancial","notes"} and m.get("path") not in indexed)
    formula_texts=[b["text"] for b in baseline["blocks"] if b["kind"]=="p"]
    formula_texts.extend(a["text"] for a in baseline.get("auxiliary",[]))
    formula_texts.extend(c["text"] for b in baseline["blocks"] if b["kind"]=="t" for row in b["rows"] for c in row)
    formulas=[]
    for text in formula_texts:
        if not re.search(r"[=＝]",text):continue
        for line in re.split(r"[\n；;]",text):
            if re.search(r"[=＝]",line):
                # Formula notes may live in a merged table cell and start with
                # an ordinal. Keep only the explicitly stated expression.
                line=re.sub(r"^.*?\([0-9]+\)","",compact(line))
                formulas.append(line)
    expense_formulas=[]
    for block in baseline["blocks"]:
        if block["kind"]!="p" or "期间费用" not in block["text"]:continue
        text=block["text"];date_list=periods(text)
        for amount in prose_amounts(text):
            prefix=text[:amount["span"][0]]
            if amount["unit"] not in {"元","万元","亿元"} or not re.search(r"期间费用(?:分别)?(?:为|金额为)[^。；;]*$",prefix):continue
            before_dates=[dt for dt in date_list if dt["span"][1]<=amount["span"][0]]
            if not before_dates:continue
            pe=before_dates[-1]["end"];start=before_dates[-1].get("start") or pe[:4]+"-01-01";sc=block["scope"] or "consolidated"
            combinations=[]
            for names in [("销售费用","管理费用","财务费用"),("销售费用","管理费用","研发费用","财务费用")]:
                records=[unique_fact(facts,(sc,pe,name,start)) for name in names]
                if not all(records):continue
                step=SCALES[amount["unit"]]*Decimal(1).scaleb(amount["value"].as_tuple().exponent)
                total=sum(Decimal(v["value"]) for v in records)
                if (total/step).quantize(Decimal(1),rounding=ROUND_HALF_UP)==(amount["value"]*SCALES[amount["unit"]]/step).quantize(Decimal(1),rounding=ROUND_HALF_UP):combinations.append(names)
            if len(combinations)==1:expense_formulas.append("期间费用="+"+".join(combinations[0]))
    if len(set(expense_formulas))==1:formulas.extend(expense_formulas[:1])
    derived_cache={}
    def resolve_fact(key):
        cache_key=tuple(key[:5])+(json.dumps(key[5],sort_keys=True),) if len(key)>5 else key
        if cache_key not in derived_cache:derived_cache[cache_key]=formula_fact(facts,key,formulas)
        return derived_cache[cache_key]
    wanted = requested_periods(data)
    target_starts={x["end"]:x.get("start") for x in (data.get("target",{}).get("details") or {}).get("target_reporting_periods",[]) if isinstance(x,dict) and x.get("end")}
    all_source = sorted({k[1] for k in facts}, reverse=True)
    if not wanted:
        cutoff = (data.get("target",{}).get("details") or {}).get("reporting_cutoff")
        wanted = sorted({cutoff, *[p for p in all_source if cutoff and p[:4] < cutoff[:4]]}, reverse=True) if cutoff else all_source
    default_unit = None; positions=[]; table_specs=[]; known_accounts=set(CORE)|PRIMARY_ACCOUNTS|{"融资租赁余额"}|{account(text.split("=",1)[0]) for text in formulas if "=" in text}|{a for (sc,pe,a),rs in facts.items() if any(x["priority"]==100 for x in rs) and not re.search(r"有限公司|有限责任公司|股份公司",a)}
    for t in (b for b in baseline["blocks"] if b["kind"]=="t"):
        if t["external"] or t["family"] == "proforma":
            continue
        own=("发行人" in t["title"] or data.get("target",{}).get("issuer_name","__none__") in t["title"]
             or ("财务" in t.get("section","") and not re.search(r"子公司|担保人|参股",t["title"])))
        if re.search(r"[\u4e00-\u9fff]{2,}(?:有限责任公司|有限公司|股份公司)",t["title"]) and "发行人" not in t["title"] and compact(data.get("target",{}).get("issuer_name","__none__")) not in compact(t["title"]):own=False
        if not own:
            continue
        u=unit(t["context"]) or t.get("unit") or default_unit
        if u:
            default_unit=u
        fs=fields(t, default_scope=t["scope"] or "consolidated", default_unit=u)
        unknown=list(unlocated_financial_cells(t,fs,u));positions.extend(unknown)
        if not fs:
            if not unknown and any(NUM.search(c["text"]) for row in t["rows"][1:] for c in row[1:]):
                positions.append({"id":f"unlocated:{t['block']}","kind":"unlocated","account":t["title"],
                    "scope":t["scope"],"period":None,"expected":None,"action":"uncovered",
                    "reason":"financial_table_period_or_unit_unresolved"})
            continue
        old_periods=sorted({f["period"] for f in fs}, reverse=True)
        active=wanted[:len(old_periods)] if wanted else old_periods
        # Map a table's periods once. Rows and ratio subcolumns share the period.
        spec={"id":len(table_specs),"family":t["family"],"title":t["title"],"baseline_block":t["block"],"baseline_periods":old_periods,
              "periods":active,"starts":target_starts,"unit":u,"scope":t["scope"] or "consolidated", "scope_evidence":t.get("scope_evidence"), "labels":sorted({f["account"] for f in fs})}
        table_specs.append(spec)
        grouped=defaultdict(list)
        basis_variants=defaultdict(set)
        for f in fs:
            basis_key=json.dumps(f.get("basis"),sort_keys=True)
            grouped[(f["account"],f["unit"],f["scope"],f["row"],basis_key)].append(f);known_accounts.add(f["account"])
            basis_variants[(f["account"],f["unit"],f["scope"])].add(basis_key)
        instances=defaultdict(int)
        for (a,measure,sc,ri,basis_key), originals in grouped.items():
            occurrence=instances[(a,measure,sc,basis_key)];instances[(a,measure,sc,basis_key)]+=1
            basis_suffix=":"+hashlib.sha256(basis_key.encode()).hexdigest()[:10] if len(basis_variants[(a,measure,sc)])>1 else ""
            for p in active:
                before=next((f for f in originals if f["period"]==p), None)
                representative=before or originals[0]
                expected_start=target_starts.get(p) or p[:4]+"-01-01" if a in FLOW or t["family"] in {"income","cash"} else None
                identity=representative.get("basis")
                fact=resolve_fact((representative["scope"],p,a,expected_start,measure,identity))
                if measure=="%" and a not in RATIOS:
                    fact=None  # A monetary literal is never a composition percentage.
                    denom=next((x["account"] for x in fs if x["row"]==t["rows"][-1][0]["row"] and x["unit"]!="%"),account(t["rows"][-1][0]["text"]))
                    if t["family"] in {"固定资产","无形资产","存货"}:denom=t["family"]
                    numerator=unique_fact(facts,(representative["scope"],p,a))
                    denominator=unique_fact(facts,(representative["scope"],p,denom))
                    fact=({"value":str(Decimal(numerator["value"])/Decimal(denominator["value"])*100),
                           "source":"composition_ratio","priority":100,"location":t["title"],
                           "calculation":{"operator":"share","dependencies":[[representative["scope"],p,name,None,"元",record.get("basis")] for name,record in [(a,numerator),(denom,denominator)]]}}
                          if numerator and denominator and Decimal(denominator["value"])>0 else None)
                conflict = bool(facts.get((representative["scope"],p,a))) and fact is None
                expected = fact["value"] if fact else before["value"] if before and not conflict else None
                positions.append({"id":f"t:{spec['id']}:{occurrence}:{sc}:{a}:{measure}:{p}{basis_suffix}","kind":"cell","table":spec["id"],
                    "account":a,"occurrence":occurrence,"label":representative["label"],"scope":representative["scope"],"period":p,"start":expected_start,
                    "unit":measure,"precision":representative["precision"],"expected":expected,"basis":identity,
                    "action":"update" if fact else "unresolved" if conflict else "retain" if before else "retain_absence" if representative["value"] is None and all(f["value"] is None for f in originals if f["period"] in active) else "unresolved",
                    "source":fact,"old":before or representative})
        # New nonzero statement accounts also belong to aggregate asset/liability
        # analysis tables. Do not expand ageing, restricted or business subsets.
        asset_accounts={"货币资金","交易性金融资产","应收票据","应收账款","预付款项","其他应收款","存货","合同资产","其他流动资产","长期股权投资","其他权益工具投资","投资性房地产","固定资产","在建工程","无形资产","长期待摊费用","其他非流动资产","使用权资产","开发支出","商誉"}
        liability_accounts={"短期借款","应付票据","应付账款","预收款项","合同负债","应付职工薪酬","应交税费","其他应付款","一年内到期的非流动负债","其他流动负债","长期借款","应付债券","长期应付款","租赁负债","预计负债","递延收益","递延所得税负债","其他非流动负债"}
        title=compact(t["title"])
        composition=None
        if re.search(r"结构|构成",title) and not re.search(r"有息|期限|受限",title):
            if "资产" in title and not any(a in title for a in asset_accounts):composition=asset_accounts
            elif "负债" in title and not any(a in title for a in liability_accounts):composition=liability_accounts
        if composition is not None and "流动" not in title and any(f["account"] in composition for f in fs):
            existing={f["account"] for f in fs}
            denominator="资产总计" if composition is asset_accounts else "负债合计"
            has_percent=any(f["unit"]=="%" for f in fs)
            for a in sorted(composition-existing):
                for pe in active:
                    fact=unique_fact(facts,(spec["scope"],pe,a))
                    if not fact or fact.get("family")!="balance" or fact["priority"]!=100 or Decimal(fact["value"])==0:continue
                    measures=[(u,fact["value"])]
                    total=unique_fact(facts,(spec["scope"],pe,denominator))
                    if has_percent:measures.append(("%",str(Decimal(fact["value"])/Decimal(total["value"])*100) if total and Decimal(total["value"]) else None))
                    for measure,value in measures:
                        positions.append({"id":f"new:{spec['id']}:{a}:{measure}:{pe}","kind":"cell","table":spec["id"],"account":a,"label":a,
                            "scope":spec["scope"],"period":pe,"unit":measure,"precision":2,"expected":value,"action":"insert","source":fact,"old":None})
        # Source-only accounts must be expected even if the model never inserts a row.
        if t["family"] in {"balance","income","cash"}:
            existing={f["account"] for f in fs}
            for s,p,a in sorted(facts):
                if s!=spec["scope"] or p not in active or a in existing or "/" in a:
                    continue
                belongs=(t["family"]=="income" and a in FLOW) or (t["family"]=="balance" and a not in FLOW and a not in RATIOS and a!="折旧")
                fact=unique_fact(facts,(s,p,a))
                if fact and a in PRIMARY_ACCOUNTS and fact["priority"]==100 and fact.get("family")==t["family"] and Decimal(fact["value"])!=0:
                    positions.append({"id":f"new:{spec['id']}:{a}:{p}","kind":"cell","table":spec["id"],
                        "account":a,"label":a,"scope":s,"period":p,"unit":u,"precision":2,
                        "expected":fact["value"],"action":"insert","source":fact,"old":None})
        if t["family"]=="noncurrent_composition":
            existing={f["account"] for f in fs}
            new_accounts={p["account"] for p in positions if p["action"]=="insert" and p["account"] not in existing}
            candidates={"递延所得税负债","递延收益","租赁负债","长期借款","长期应付款","其他非流动负债"}
            for a in sorted(new_accounts & candidates):
                for p in active:
                    f=unique_fact(facts,(spec["scope"],p,a))
                    d=unique_fact(facts,(spec["scope"],p,"非流动负债合计"))
                    if not f or Decimal(f["value"])==0:continue
                    for measure,value in [(u,f["value"]),("%",str(Decimal(f["value"])/Decimal(d["value"])*100) if d and Decimal(d["value"])>0 else None)]:
                        positions.append({"id":f"new:{spec['id']}:{a}:{measure}:{p}","kind":"cell","table":spec["id"],
                            "account":a,"label":a,"scope":spec["scope"],"period":p,"unit":measure,"precision":2,
                            "expected":value,"action":"insert","source":f,"old":None})
    # Match long labels first. Every original citation survives in the denominator.
    labels=sorted({*(a.split("/")[-1] for a in known_accounts if len(a.split("/")[-1])>=2 and re.search(r"[\u4e00-\u9fff]|EBITDA",a.split("/")[-1])),*ALIASES},key=len,reverse=True)
    label_rx=re.compile("|".join(re.escape(a) for a in labels)) if labels else re.compile(r"(?!x)x")
    qualified_accounts=defaultdict(set);segment_scopes=defaultdict(set)
    segment_names={k[2].split("/")[1] for k in facts if k[2].startswith("segment/")}
    for key in facts:
        if key[2].startswith("segment/"):segment_scopes[(key[1],key[2])].add(key[0])
        if "/" in key[2]:qualified_accounts[key[2].split("/")[-1]].add(key[2])
    declared=sorted({x.get("end") for x in data.get("source_reporting_periods",[]) if x.get("end")})
    baseline_cutoff=max(declared or [pe for t in table_specs for pe in t["baseline_periods"]],default=None)
    baseline_annual=max((pe for pe in {*declared,*(pe for t in table_specs for pe in t["baseline_periods"])} if pe.endswith("-12-31") and (not baseline_cutoff or pe<=baseline_cutoff)),default=None)
    source_starts={x["end"]:x["start"] for x in data.get("source_reporting_periods",[]) if x.get("end") and x.get("start")}
    for b in baseline["blocks"]:
        if b["kind"]!="p" or b["external"]:
            continue
        txt=b["text"]; all_dates=periods(txt);ps=[dt for dt in all_dates if dt["role"]=="data_period"];spans=[p["span"] for p in all_dates]
        occurrences=list(label_rx.finditer(compact(txt)))
        if not occurrences:
            continue
        last_amount=None;last_amount_basis=None
        actors=list(actor_rx.finditer(txt))
        candidates=prose_amounts(txt)
        grouped=defaultdict(list);amount_groups={}
        for i,m in enumerate(candidates):
            prior=txt[max(0,m["span"][0]-200):m["span"][0]]
            hits=list(label_rx.finditer(compact(prior)))
            if hits:
                # A label occurrence starts a new series, including a repeated
                # historical reference later in the same paragraph.
                all_hits=list(label_rx.finditer(compact(txt[:m["span"][0]])))
                key=(account(hits[-1][0]),all_hits[-1].start(),m["unit"])
                grouped[key].append(i);amount_groups[i]=key
        old_periods=sorted({x["end"] for x in ps})
        for index,m in enumerate(candidates):
            if any(a<=m["span"][0]<z for a,z in spans):
                continue
            prior=txt[max(0,m["span"][0]-200):m["span"][0]]
            hits=list(label_rx.finditer(compact(prior)))
            if not hits or not list(label_rx.finditer(compact(re.split(r"[。；;]",prior)[-1]))):
                lo,hi=clause_span(txt,m["span"][0])
                positions.append({"id":f"unlocated-prose:{b['block']}:{m['span'][0]}","kind":"unlocated",
                    "block":b["block"],"clause_span":[lo,hi],"account":txt[lo:hi],"scope":b["scope"],"period":None,
                    "expected":None,"action":"uncovered","reason":"narrative_financial_identity_unresolved"})
                continue
            a=account(hits[-1][0])
            qualified=set(qualified_accounts.get(a,())) if a not in PRIMARY_ACCOUNTS else set()
            category=next((c for c in {"固定资产","无形资产","存货"} if c in prior),None)
            if category:qualified={x for x in qualified if x.startswith(category+"/")}
            if len(qualified)==1:a=next(iter(qualified))
            prior_ps=[p for p in ps if p["span"][1]<=m["span"][0]]
            op=prior_ps[-1]["end"] if prior_ps else None
            raw_account=account(hits[-1][0])
            group=grouped.get(amount_groups.get(index),[])
            prefix=txt[:candidates[group[0]]["span"][0]] if group else ""
            group_labels=list(label_rx.finditer(prefix))
            contiguous=len(group)>1 and all(re.fullmatch(r"[、，,及和与\s]*",txt[candidates[left]["span"][1]:candidates[right]["span"][0]]) for left,right in zip(group,group[1:]))
            series=contiguous or bool(group_labels and ("分别" in prefix[group_labels[-1].end():] or re.search(r"分别(?:实现|取得|发生)?$",compact(prefix[:group_labels[-1].start()]))))
            # Several components at one explicit date are not a time series,
            # even if an earlier sentence mentions the reporting-period vector.
            if group:
                local_lo,_=clause_span(txt,candidates[group[0]]["span"][0])
                local_prefix=txt[local_lo:candidates[group[0]]["span"][0]]
                local_dates={d["end"] for d in periods(local_prefix) if d["role"]=="data_period"}
                if len(local_dates)==1 and not re.search(r"最近|近[一二三四两0-9]+年|报告期",local_prefix):series=False
            implicit=bool(re.search(r"最近[一二三四两0-9]+年|近[一二三四两0-9]+年|报告期|20\d{2}[-—–]20\d{2}年度",txt))
            declared_group=bool(series and implicit and declared and len(group)==len(declared) and set(old_periods).issubset(set(declared)))
            if series and len(group)>1:
                seq=declared if declared_group else old_periods or declared
                if len(group)==len(seq):
                    offset=group.index(index);op=seq[offset]
                else:
                    op=None
            elif not op and re.search(r"最近一期|最近期末|截至报告期末",txt) and declared:
                op=declared[-1]
            np=wanted[0] if wanted and op and op==baseline_cutoff else op
            if series and len(group)>1 and old_periods and baseline_cutoff in old_periods and (not declared or set(old_periods)==set(declared)) and len(group)==len(old_periods) and len(wanted)==len(old_periods):
                np=sorted(wanted)[group.index(index)]
            if declared_group and len(wanted)==len(declared):np=sorted(wanted)[group.index(index)]
            segment=None
            segment_hits=[(hit.end(),name) for name in segment_names for hit in re.finditer(re.escape(name)+r"(?:板块|业务|收入|成本)",txt[:m["span"][0]])]
            segment_concept={"主营业务收入":"营业收入","主营业务成本":"营业成本","其他业务收入":"营业收入","其他业务成本":"营业成本"}.get(raw_account,raw_account)
            if segment_hits and segment_concept in {"营业收入","营业成本","营业毛利润","营业毛利率"}:
                segment=max(segment_hits)[1];a="segment/"+segment+"/"+segment_concept
            clause_prior=re.split(r"[。；;]",prior)[-1]
            other_entity=bool(re.search(r"担保人|担保方|担保公司|增信主体|全国|全省|全市|全行业",clause_prior))
            lo,_=clause_span(txt,m["span"][0])
            owners=[h for h in actors if lo<=h.start()<m["span"][0]]
            related=bool(owners and owners[-1][0] in foreign_aliases and not segment)
            if related:other_entity=True
            if other_entity:np=op
            financial_suffix=compact(prior)[hits[-1].end():]
            before_account=compact(prior)[:hits[-1].start()]
            constraint=bool(re.search(r"不(?:得)?超过|不低于|不得低于|高于|低于|超过|达到.*条件",financial_suffix))
            ambiguous=bool(re.search(r"增加|减少|增长|下降|上升|变动额|差额|减幅|增幅|投资额|投资|原值|原价|账面净值|累计折旧|累计摊销|减值准备|不含|扣除|剔除",financial_suffix)
                           or re.search(r"(?:[0-9一二三四五六七八九十]+年(?:以上|以下)|前[0-9一二三四五六七八九十]+大|受限|关联方|其他|长期|短期|经营性|投资性)(?:的)?$|对[^。；;，,]{1,40}(?:的)?$",before_account))
            if constraint:np=op
            sc=b["scope"] or "consolidated";value=m["value"]
            if a=="实收资本" and wanted and "风险" in str(b.get("section", "")) and "发行人" in clause_prior and re.search(r"尚未|未缴|未到位|不能及时实缴",txt) and not re.search(r"历史|当年|重组|增幅|增长|比较",clause_prior):
                if op in {baseline_cutoff,baseline_annual}:
                    annual=[pe for pe in wanted if pe.endswith("-12-31")]
                    np=max(annual) if op and op.endswith("-12-31") and annual else wanted[0]
                else:ambiguous=True  # An older historical snapshot is not a proven current-period reference.
            if segment:
                matching=segment_scopes.get((np,a),set())
                if not matching:matching=segment_scopes.get((np,a.rsplit("/",1)[0]+"/营业收入"),set())
                if len(matching)==1:sc=next(iter(matching))
            foreign_reference=not segment and bool(re.search(r"子公司|参股公司|标的公司|标的资产",clause_prior))
            if foreign_reference:other_entity=True;np=op
            expected_start=(target_starts.get(np) or (np[:4]+"-01-01" if np else None)) if a in FLOW or a.startswith(("cash/","income/","segment/")) else None
            basis_lo,basis_hi=clause_span(txt,m["span"][0])
            identity=fact_basis({"title":txt[basis_lo:basis_hi],"family":"income" if a in FLOW else "balance"},a,a)
            fact=resolve_fact((sc,np,a,expected_start,m["unit"],identity)) if np and not other_entity and not constraint and not ambiguous else None
            if fact is None and np and a=="营业收入" and not segment and not other_entity and not ambiguous and not constraint and "发行人" in clause_prior and not re.search(r"其中|主营|部分",clause_prior):
                mapped=unique_fact(facts,(sc,np,"营业总收入",expected_start))
                if mapped and mapped.get("mapping")=="explicit_main_statement_revenue_total":fact=mapped
            if other_entity:ambiguous=False
            if not ambiguous and not constraint and m["unit"]=="%" and last_amount and a in PRIMARY_ACCOUNTS and a not in FLOW and a!=last_amount and re.search(r"占|比重|比例",clause_prior):
                denominator_name=a
                denominator=unique_fact(facts,(sc,np,a,None,"元",identity));numerator=unique_fact(facts,(sc,np,last_amount,None,"元",last_amount_basis))
                a=last_amount+"/占"+a+"比例"
                fact=({"value":str(Decimal(numerator["value"])/Decimal(denominator["value"])*100),
                       "source":"narrative_ratio","location":txt,"priority":100,
                       "calculation":{"operator":"share","dependencies":[[sc,np,name,None,"元",record.get("basis")] for name,record in [(last_amount,numerator),(denominator_name,denominator)]]}}
                      if numerator and denominator and Decimal(denominator["value"])>0 else None)
            elif m["unit"]=="%" and raw_account=="营业收入" and re.search(r"占营业收入",clause_prior) and not other_entity:
                clause_accounts=list(label_rx.finditer(compact(txt[lo:m["span"][0]])))
                numerator=next((account(h[0]) for h in reversed(clause_accounts) if account(h[0])!="营业收入"),None)
                if numerator:
                    a=numerator+"/占营业收入比例"
                    n=resolve_fact((sc,np,numerator,expected_start,"元")) if np else None
                    d=unique_fact(facts,(sc,np,"营业收入",expected_start)) if np else None
                    fact=({"value":str(Decimal(n["value"])/Decimal(d["value"])*100),"source":"narrative_ratio","priority":100,"location":txt,
                           "calculation":{"operator":"share","dependencies":[[sc,np,name,expected_start,"元",record.get("basis")] for name,record in [(numerator,n),("营业收入",d)]]}} if n and d and Decimal(d["value"]) else None)
            elif m["unit"] in {"元","万元","亿元"}:
                last_amount=a if fact and not ambiguous and not constraint else None
                last_amount_basis=identity if last_amount else None
            elif m["unit"]=="%" and a not in RATIOS and (not fact or fact.get("source") not in {"project_formula","narrative_ratio"}):
                fact=None
            basis_lo,basis_hi=clause_span(txt,m["span"][0])
            identity=fact_basis({"title":txt[basis_lo:basis_hi],"family":"income" if a in FLOW else "balance"},a,a)
            if fact and fact.get("composition_business") and (identity["range"]!="finance_lease" or identity["maturity"]!="unclassified"):
                fact=None;ambiguous=True
            change=narrative_change(facts,a,m["unit"],clause_prior,financial_suffix,wanted,declared,identity,sc) if ambiguous and not other_entity and not constraint else None
            metric_type="literal";comparison_period=None
            if change:
                fact,metric_type,np,comparison_period=change
                op=baseline_cutoff;ambiguous=False;expected_start=np[:4]+"-01-01" if a in FLOW else None
            if fact and fact.get("source") not in {"project_formula","narrative_ratio","composition_ratio","verified_derivation"}:
                fact=unique_fact(facts,(sc,np,a,expected_start,m["unit"],identity))
            conflict=bool(facts.get((sc,np,a))) and fact is None and not other_entity and not constraint
            positions.append({"id":f"p:{b['block']}:{m['span'][0]}","kind":"prose","block":b["block"],
                "text":txt,"section":b.get("section"),"paragraph_id":b.get("paragraph_id"),"heading_path":b.get("heading_path",[]),"clause_span":list(clause_span(txt,m["span"][0])),"account":a,"scope":sc,"period":np,"start":expected_start,"old_period":op,"unit":m["unit"],
                "precision":max(0,-value.as_tuple().exponent) if value is not None else 2,
                "expected":None if related else fact["value"] if fact else str(value*SCALES[m["unit"]]) if value is not None and np==op and not ambiguous and not conflict and (op is not None or constraint) else None,
                "action":"unresolved" if related else "update" if fact else "retain" if np==op and not ambiguous and not conflict and (op is not None or constraint) else "unresolved",
                "reason":"related_entity_source_unresolved" if related else "narrative_delta_or_subset" if ambiguous else "financial_constraint_preserved" if constraint else None,"source":fact,"basis":identity,"metric_type":metric_type,"comparison_period":comparison_period,
                "span":m["span"],"old_literal":m["literal"],"unit_suffix":m["unit_suffix"],
                "period_binding":{"role":"data_period","source_period":op,"target_period":np,"group":amount_groups.get(index)},
                "period_index":group.index(index) if series and len(group)>1 and (declared_group or len(group)==len(old_periods)) else None,
                "period_count":len(group) if series and len(group)>1 and (declared_group or len(group)==len(old_periods)) else None,
                "implicit_periods":declared_group,"group":amount_groups.get(index),
                "source_periods":declared if declared_group else old_periods,"target_periods":sorted(wanted) if declared_group else None,
                "source_starts":{**source_starts,**{dt["end"]:dt["start"] for dt in ps if dt.get("start")}}})
    for auxiliary in baseline.get("auxiliary",[]):
        for amount in prose_amounts(auxiliary["text"]):
            hits=list(label_rx.finditer(compact(auxiliary["text"][:amount["span"][0]])))
            if hits:
                positions.append({"id":f"aux:{auxiliary['part']}:{amount['span'][0]}","kind":"unlocated",
                    "account":account(hits[-1][0]),"scope":scope(auxiliary["text"]),"period":None,
                    "expected":None,"action":"uncovered","reason":"auxiliary_financial_reference_unlocated"})
    positions.extend(disclosure_requirements(baseline,facts,wanted,positions))
    for position in positions:
        if position["kind"] != "cell" or position.get("expected") is not None:
            continue
        estimate = partial_formula_fact(facts, (position["scope"], position["period"], position["account"],
                                               position.get("start"), position["unit"], position.get("basis")), formulas)
        if estimate is not None:
            position.update(partial_calculation=estimate, action="unresolved", reason="formula_dependency_unresolved")
    for position in positions:
        position.setdefault("requirement_type","retain" if position.get("action") in {"retain","retain_absence"} else "add" if position.get("action")=="insert" or position["kind"]=="disclosure" else "update")
    return {"version":VERSION,"identity_version":"financial-identity-v2","requirements_version":"financial-requirements-v1","input_hash":data.get("input_hash"),"baseline_sha256":data.get("baseline_sha256"),
            "positions":positions,"tables":table_specs,"unresolved":unresolved,"formula_definitions":formulas,
            "source_value_states":[r for layout in layouts for r in layout.get("_financial_value_states",[])],
            "source_facts":[{"scope":s,"period":p,"account":a,**r} for (s,p,a),rs in facts.items() for r in rs]}

def write_plan(data, layouts, path):
    plan=build_plan(data,layouts)
    Path(path).write_text(json.dumps(plan,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    return plan


def disclosure_requirements(baseline, facts, wanted, positions):
    """An existing account analysis establishes applicability, not every note."""
    headings={}
    for block in baseline["blocks"]:
        if block["kind"]!="p" or block.get("external"):continue
        text=compact(block["text"])
        if len(text)>80 or "。" in text:continue
        label=account(re.sub(r"(?:情况|构成|变动|明细)?分析$","",text))
        if label in PRIMARY_ACCOUNTS:headings[label]=block
    result=[]
    existing={(p.get("account"),p.get("scope"),p.get("period"),p.get("basis",{}).get("parent")) for p in positions if p.get("kind")=="cell"}
    for (sc,period,concept),records in facts.items():
        if wanted and period!=wanted[0]:continue
        eligible=[r for r in records if r.get("disclosure_account") in headings and not r.get("main_statement")]
        for parent in sorted({r["disclosure_account"] for r in eligible}):
            choices=[r for r in eligible if r["disclosure_account"]==parent]
            if (concept,sc,period,choices[0].get("basis",{}).get("parent")) in existing:continue
            sample=unique_fact({(sc,period,concept):choices},(sc,period,concept))
            if not sample:continue
            heading=headings[parent]
            ident=hashlib.sha256(json.dumps([parent,concept,sc,period,sample.get("basis")],ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:20]
            result.append({"id":"disclosure:"+ident,"kind":"disclosure","account":concept,"scope":sc,"period":period,
                "start":sample.get("start"),"expected":sample["value"],"unit":"万元","precision":2,"action":"insert",
                "basis":sample.get("basis"),"source":sample,"context_account":parent,"section":heading.get("section"),
                "anchor_block":heading["block"],"anchor_text":heading["text"],"applicability":"existing_account_analysis"})
    return result


def classification_successor(position, fields_in_table, plan):
    """Explicit enumeration plus separately sourced members, never equal sums."""
    members=classification_parts(position.get("label",position["account"]))
    if not members:return None
    found=[]
    for member in members:
        choices=[v for v in fields_in_table if v["account"]==member and v["period"]==position["period"] and v["scope"]==position["scope"] and v["value"] is not None]
        evidence=[r for r in plan.get("source_facts",[]) if r["account"]==member and r["period"]==position["period"] and r["scope"]==position["scope"]]
        if len(choices)!=1 or not evidence:return None
        field=choices[0]
        if not any(same_basis(field.get("basis"),r.get("basis")) and Decimal(field["value"])==Decimal(r["value"]) for r in evidence):return None
        found.append(member)
    return found


def classification_parts(label):
    members=[account(x) for x in re.split(r"[、及和与]",label)]
    return members if len(members)>=2 and len(set(members))==len(members) and all(len(m)>=2 and "其他" not in m for m in members) else []

def display(value, measure, precision):
    n=(Decimal(value)/SCALES[measure]).quantize(Decimal(1).scaleb(-precision),rounding=ROUND_HALF_UP)
    return f"{n:,.{precision}f}"

def select_tables(plan, blocks):
    tables=[t for t in blocks if t["kind"]=="t"];matched={};cache={}
    for spec in plan.get("tables",[]):
        scored=[];expected=set(spec.get("labels",[]))
        identifier=re.search(r"表\s*\d+(?:\s*[-—]\s*\d+)+",spec["title"])
        for t in tables:
            candidate_id=re.search(r"表\s*\d+(?:\s*[-—]\s*\d+)+",t["title"])
            same_identity=bool(identifier and candidate_id and compact(identifier[0])==compact(candidate_id[0]))
            compatible=t["family"]==spec["family"] or (same_identity and t["family"].startswith("analysis:") and spec["family"].startswith("analysis:"))
            if not compatible or (t["scope"] or "consolidated")!=spec["scope"] or t["external"]:continue
            key=(spec["scope"],spec["unit"])
            parsed=t.setdefault("_field_cache",{})
            if key not in parsed:parsed[key]=fields(t,default_scope=spec["scope"],default_unit=spec["unit"])
            fs=parsed[key]
            account_set=t.setdefault("_account_cache",{}).get(key)
            if account_set is None:account_set={f["account"] for f in fs};t["_account_cache"][key]=account_set
            inherited={a for a in expected-account_set if classification_parts(a) and set(classification_parts(a))<=account_set}
            score=len((expected & account_set)|inherited)/max(1,len(expected))
            scored.append((score,t,fs))
        best=max((n for n,t,fs in scored),default=0)
        chosen=[(t,fs) for n,t,fs in scored if n==best and n>=.9]
        if len(chosen)>1:
            if identifier:
                anchored=[(t,fs) for t,fs in chosen if (candidate_id:=re.search(r"表\s*\d+(?:\s*[-—]\s*\d+)+",t["title"])) and compact(identifier[0])==compact(candidate_id[0])]
                if len(anchored)==1:chosen=anchored
        matched[spec["id"]]=chosen[0][0] if len(chosen)==1 else None
        if len(chosen)==1:cache[spec["id"]]=chosen[0][1]
    assigned=defaultdict(list)
    for identity,t in matched.items():
        if t is not None:assigned[t["block"]].append(identity)
    for identities in assigned.values():
        if len(identities)>1:
            for identity in identities:matched[identity]=None;cache.pop(identity,None)
    return matched,cache


def narrative_references(text, accounts):
    """Literal amount references for a stable paragraph anchor, independently
    of whether the model kept every original amount or rewrote other prose."""
    labels={*ALIASES,*PRIMARY_ACCOUNTS,*(a.split("/")[-1] for a in accounts if "/占" not in a)}
    labels={a for a in labels if len(a)>=2 and re.search(r"[\u4e00-\u9fff]|EBITDA",a)}
    rx=re.compile("|".join(re.escape(a) for a in sorted(labels,key=len,reverse=True)))
    result=[];previous=None
    for m in prose_amounts(text):
        prefix=text[max(0,m["span"][0]-200):m["span"][0]]
        hits=list(rx.finditer(compact(prefix)))
        if not hits:continue
        a=account(hits[-1][0]);ps=[d for d in periods(text) if d["role"]=="data_period" and d["span"][1]<=m["span"][0]]
        suffix=compact(prefix)[hits[-1].end():]
        metric_type="literal"
        if re.search(r"增加|减少|增长|下降|上升|增幅|降幅",suffix):
            decreasing=bool(re.search(r"减少|下降|降幅",suffix))
            metric_type=("decline" if decreasing else "growth") if m["unit"]=="%" else "decrease" if decreasing else "difference"
            ps=[d for d in ps if not re.search(r"(?:较|比)$",text[max(0,d["span"][0]-2):d["span"][0]])]
        if m["unit"]=="%" and a in PRIMARY_ACCOUNTS and previous and a!=previous and "占" in prefix:
            a=previous+"/占"+a+"比例"
        elif m["unit"] in {"元","万元","亿元"}:
            previous=a
        full_hits=list(rx.finditer(compact(text[:m["span"][0]])))
        group=(a,full_hits[-1].start() if full_hits else -1,m["unit"],metric_type)
        lo,_=clause_span(text,m["span"][0])
        local_dates=[d for d in ps if d["span"][0]>=lo]
        basis_text=compact(prefix)[max(0,hits[-1].start()-12):]
        result.append({**m,"account":a,"period":ps[-1]["end"] if ps else None,"start":ps[-1]["start"] if ps else None,"metric_type":metric_type,
                       "basis":fact_basis({"title":basis_text},a,a),"_group":group,"_dates":local_dates})
    groups=defaultdict(list)
    for entry in result:groups[entry["_group"]].append(entry)
    for entries in groups.values():
        dates=entries[0]["_dates"]
        unique=list(dict.fromkeys((d["end"],d["start"]) for d in dates))
        if len(entries)>1 and len(unique)==len(entries):
            for entry,(period,start) in zip(entries,unique):entry["period"]=period;entry["start"]=start
    for entry in result:entry.pop("_group",None);entry.pop("_dates",None)
    return result

def reference_account(key):
    if "/占" in key and key.endswith("比例"):
        return "/".join(key.split("/")[-2:])
    return key.split("/")[-1]


def source_scope_conflicts(plan, matched, field_cache):
    """Independent source evidence can veto a weak, inherited scope.

    Do not change the frozen expected values to fit the model. Leave conflicting
    positions unresolved, retaining the full denominator and the original Word.
    Explicit captions/sections remain authoritative so genuine errors there
    can still be repaired. Reuse parsed fields and main-statement facts.
    """
    facts=defaultdict(list)
    for item in plan.get("source_facts",[]):
        if item.get("priority")==100 and item.get("family") in {"balance","income","cash"}:
            facts[(item["scope"],item["period"],item["account"])].append(item)
    conflicts=set()
    for spec in plan.get("tables",[]):
        identity=spec["id"];table=matched.get(identity)
        if table is None or spec.get("scope_evidence") in {"explicit","section","issuer_caption"}:
            continue
        for field in field_cache.get(identity,[]):
            if field["account"] not in PRIMARY_ACCOUNTS or field["unit"] not in {"元","万元","亿元"} or field["value"] is None:
                continue
            observed=decimal(field["text"])
            def fact_for(basis):
                key=(basis,field["period"],field["account"])
                return unique_fact(facts,(*key,field["start"])) if field.get("start") else unique_fact(facts,key)
            own=fact_for(spec["scope"])
            if own and observed==decimal(display(own["value"],field["unit"],field["precision"])):
                continue
            other=fact_for("parent" if spec["scope"]=="consolidated" else "consolidated")
            if other and observed==decimal(display(other["value"],field["unit"],field["precision"])):
                conflicts.add(identity);break
    basis_requirements=defaultdict(list)
    for position in plan["positions"]:
        if position["kind"]=="cell" and position.get("basis") and position.get("expected") is not None:
            basis_requirements[position["table"]].append(position)
    for identity,positions in basis_requirements.items():
        actual=defaultdict(list)
        for field in field_cache.get(identity,[]):actual[(field["account"],field["scope"],field["unit"])].append(field.get("basis"))
        for position in positions:
            candidates=actual.get((position["account"],position["scope"],position["unit"]),[])
            if candidates and not any(same_basis(basis,position["basis"]) for basis in candidates):
                conflicts.add(identity);break
    return conflicts


def audit(plan, blocks, selection=None):
    matched,field_cache=selection or select_tables(plan,blocks)
    disclosure_accounts={p["account"] for p in plan["positions"] if p["kind"]=="disclosure"}
    scope_conflicts=source_scope_conflicts(plan,matched,field_cache)
    field_index={};label_index={}
    for identity,fs in field_cache.items():
        by_key=defaultdict(list);by_label=defaultdict(list)
        for entry in fs:
            by_key[(entry["account"],entry["scope"],entry["period"],entry["unit"])].append(entry)
            by_label[(entry["account"],entry["scope"],entry["unit"])].append(entry)
        field_index[identity]=by_key;label_index[identity]=by_label
    paragraphs=[p for p in blocks if p["kind"]=="p"]
    def shape(txt):
        marker=re.match(r"^\s*(\d+)[、.]",txt)
        suffix=txt[marker.end():] if marker else txt
        def annotation(match):
            text=match[1]
            for dt in reversed(periods(text)):text=text[:dt["span"][0]]+text[dt["span"][1]:]
            return "" if periods(match[1]) and not re.sub(r"[、，,及和与\s]","",text) else match[0]
        suffix=re.sub(r"[（(]([^）)]+)[）)]",annotation,suffix)
        suffix=REPORT_RELATIVE.sub("@report@",REPORT_SERIES.sub("@report@",suffix))
        return (marker[1]+":" if marker else "")+compact(NUM.sub("#",DATE.sub("@",suffix)))
    prose_index=defaultdict(list);anchor_index=defaultdict(list);amount_cache={};period_cache={};old_amount_cache={};shape_cache={}
    paragraph_ids=defaultdict(list);deleted_index=defaultdict(list);semantic_index=defaultdict(list);reference_cache={}
    semantic_keys={reference_account(p["account"]).split("/占",1)[0] for p in plan["positions"] if p["kind"]=="prose"}
    semantic_labels=semantic_keys|{label for label in ALIASES if account(label) in semantic_keys}
    semantic_rx=re.compile("|".join(re.escape(label) for label in sorted(semantic_labels,key=len,reverse=True))) if semantic_labels else None
    for b in paragraphs:
        prose_index[shape(b["text"])].append(b)
        marker=re.match(r"^\s*(\d+)[、.]",b["text"])
        if marker:anchor_index[(b.get("section"),marker[1])].append(b)
        if b.get("paragraph_id"):paragraph_ids[(b.get("section"),b["paragraph_id"])].append(b)
        if b.get("deleted_text"):deleted_index[(b.get("section"),b["deleted_text"])].append(b)
        if semantic_rx and not b["external"] and ("。" in b["text"] or prose_amounts(b["text"])):
            for name in {account(m[0]) for m in semantic_rx.finditer(compact(b["text"]))}:
                semantic_index[(b.get("section"),name)].append(b)
    copies=defaultdict(set)
    for p in plan["positions"]:
        if p["kind"]=="cell":copies[(p["table"],p["account"],p["unit"],p["scope"],json.dumps(p.get("basis"),sort_keys=True))].add(p.get("occurrence",0))
    grouped_prose=defaultdict(list)
    for p in plan["positions"]:
        if p["kind"]=="prose":grouped_prose[p["block"]].append(p)
    mapped_labels=defaultdict(set)
    for original in plan["positions"]:
        label=(original.get("source") or {}).get("original_label")
        if original["kind"]=="cell" and label:mapped_labels[(original["table"],original["account"])].add(label)
    shape_cache={text:shape(text) for text in {p["text"] for p in plan["positions"] if p["kind"]=="prose"}}
    items=[]
    for p in plan["positions"]:
        result={**p,"verdict":"uncovered","target":None}
        if p.get("table") in scope_conflicts:
            result.update(verdict="unresolved",reason="financial_scope_source_conflict")
            items.append(result);continue
        if p["kind"]=="unlocated":items.append(result);continue
        if p["kind"]=="disclosure":
            hits=[]
            for block in blocks:
                if block.get("external") or block.get("section")!=p.get("section"):continue
                if block["kind"]=="t" and caption_account(block["title"])==p["context_account"]:
                    for field in fields(block,default_scope=block.get("scope") or p["scope"],default_unit=block.get("unit")):
                        if field["account"]==p["account"] and field["period"]==p["period"] and field["scope"]==p["scope"] and same_basis(field.get("basis"),p.get("basis")) and (not p.get("start") or (field.get("start") or field["period"][:4]+"-01-01")==p["start"]):
                            hits.append((field["value"],{"block":block["block"],"row":field["row"],"cell":field["cell"]}))
                elif block["kind"]=="p" and p["context_account"] in block["text"] and (scope(block["text"]) or block.get("scope"))==p["scope"]:
                    for ref in narrative_references(block["text"],disclosure_accounts):
                        if ref["account"]==reference_account(p["account"]) and ref["period"]==p["period"] and (not p.get("start") or ref.get("start")==p["start"]):
                            hits.append((str(ref["value"]*SCALES[ref["unit"]]),{"block":block["block"],"span":ref["span"]}))
            result["verdict"]="missing"
            if len(hits)==1:
                value,target=hits[0];result["target"]=target
                result["verdict"]="correct" if value is not None and display(value,p["unit"],p["precision"])==display(p["expected"],p["unit"],p["precision"]) else "wrong"
            elif len(hits)>1:result.update(verdict="unresolved",reason="disclosure_alignment_ambiguous")
            items.append(result);continue
        if p["kind"]=="cell" and matched.get(p["table"]):
            successor=classification_successor(p,field_cache[p["table"]],plan)
            if successor:
                result.update(verdict="correct",reason="classification_succeeded",satisfied_by=successor)
                items.append(result);continue
        if p["action"]=="retain_absence" and p["expected"] is None:
            result["verdict"]="unresolved";items.append(result);continue
        absence=p["expected"] is None and p["action"]=="retain"
        if p.get("partial_calculation") and p.get("expected") is None:
            result.update(verdict="unresolved", reason="formula_dependency_unresolved", partial_written=False)
            table = matched.get(p.get("table"))
            if table:
                candidates = [field for field in field_cache[p["table"]]
                              if field["account"] == p["account"] and field["period"] == p["period"]
                              and field["scope"] == p["scope"] and field["unit"] == p["unit"]
                              and same_basis(field.get("basis"), p.get("basis"))]
                if len(candidates) == 1:
                    field = candidates[0]
                    result["target"] = {"block": table["block"], "row": field["row"],
                                        "cell": field["cell"], "text": field["text"]}
                    result["partial_written"] = compact(field["text"]) == compact(partial_formula_text(p))
            items.append(result);continue
        if p["expected"] is None and not absence:
            result["verdict"]="unresolved";items.append(result);continue
        if p["kind"]=="cell":
            t=matched.get(p["table"])
            if t:
                fs=field_cache[p["table"]]
                candidates=[f for f in field_index[p["table"]].get((p["account"],p["scope"],p["period"],p["unit"]),[]) if (not p.get("start") or (f.get("start") or f["period"][:4]+"-01-01")==p["start"]) and (not p.get("basis") or same_basis(f.get("basis"),p["basis"]))]
                count=len(copies[(p["table"],p["account"],p["unit"],p["scope"],json.dumps(p.get("basis"),sort_keys=True))])
                if len(candidates)==count and p.get("occurrence",0)<len(candidates):
                    f=sorted(candidates,key=lambda x:x["row"])[p.get("occurrence",0)]
                    result["target"]={"block":t["block"],"row":f["row"],"cell":f["cell"],"text":f["text"]}
                    if absence:
                        result["verdict"]="correct" if compact(f["text"])==compact((p.get("old") or {}).get("text","")) else "wrong"
                    else:
                        wanted=display(p["expected"],p["unit"],p["precision"])
                        result["verdict"]="correct" if decimal(f["text"])==decimal(wanted) else "missing" if f["value"] is None else "wrong"
                elif not candidates:
                    present=label_index[p["table"]].get((p["account"],p["scope"],p["unit"]),[])
                    alternatives=mapped_labels[(p["table"],p["account"])]
                    changed_label=any(f["account"] in alternatives and f["scope"]==p["scope"] and f["unit"]==p["unit"] for f in fs)
                    if not present and changed_label:
                        result["reason"]="financial_concept_label_changed"
                    elif not present and not absence:
                        result["verdict"]="missing";result["target"]={"block":t["block"],"insert":True}
        else:
            candidates=[b for b in prose_index.get(shape_cache[p["text"]],[]) if not b["external"] and b.get("section")==p.get("section")]
            fallback=False
            if not candidates:
                linked=paragraph_ids.get((p.get("section"),p.get("paragraph_id")),[]) if p.get("paragraph_id") else []
                if not linked:linked=deleted_index.get((p.get("section"),p["text"]),[])
                linked=[b for b in linked if not b["external"]]
                if len(linked)==1:candidates=linked;fallback=True
            if not candidates:
                marker=re.match(r"^\s*(\d+)[、.]",p["text"])
                group=grouped_prose[p["block"]]
                if marker:
                    token=p["account"].split("/")[1] if "/" in p["account"] else p["account"]
                    candidates=[b for b in anchor_index.get((p.get("section"),marker[1]),[]) if token in compact(b["text"]) and not b["external"]]
                    fallback=bool(candidates)
            if not candidates:
                token=reference_account(p["account"]).split("/占",1)[0]
                # Semantic fallback requires the same section and an explicit
                # account. Same amounts and physical paragraph numbers are not anchors.
                candidates=[b for b in semantic_index.get((p.get("section"),token),[]) if
                            (p.get("scope") in {None,"consolidated"} and scope(b["text"])!="parent" or scope(b["text"])==p.get("scope"))]
                if len(candidates)>1 and p.get("heading_path"):
                    scoped=[b for b in candidates if b.get("heading_path")==p["heading_path"]]
                    if scoped:candidates=scoped
                fallback=bool(candidates)
            if len(candidates)==1:
                b=candidates[0]
                if fallback:
                    group=grouped_prose[p["block"]]
                    result["target"]={"block":b["block"],"anchor_only":True}
                    reference_key=(b["block"],p["block"])
                    if reference_key not in reference_cache:reference_cache[reference_key]=narrative_references(b["text"],[x["account"] for x in group])
                    refs=reference_cache[reference_key]
                    key=reference_account(p["account"])
                    choices=[x for x in refs if x["account"]==key and x["unit"]==p["unit"] and x.get("metric_type","literal")==p.get("metric_type","literal") and x["period"] in {p["period"],p.get("old_period")} and
                             (p.get("metric_type","literal")!="literal" or not p.get("basis") or same_basis(x.get("basis"),p["basis"]))]
                    same=[x for x in group if x["account"]==p["account"] and x["unit"]==p["unit"] and x.get("metric_type","literal")==p.get("metric_type","literal")]
                    current_choices=[x for x in choices if x["period"]==p["period"]]
                    same_period=[x for x in same if x["period"]==p["period"]]
                    if len(same_period)==1 and current_choices and (len(current_choices)==1 or all(x["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) for x in current_choices)):
                        choices=current_choices[:1];same=same_period
                    if len(choices)==len(same)==1:
                        m=choices[0]
                        result["target"]={"block":b["block"],"span":m["span"],"text":m["literal"]}
                        correct=m["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) and m["period"]==p["period"]
                        result["verdict"]="correct" if correct else "missing" if p["action"]=="update" and m["period"]==p["old_period"] else "wrong"
                else:
                    if b["block"] not in amount_cache:amount_cache[b["block"]]=prose_amounts(b["text"])
                    if p["block"] not in old_amount_cache:old_amount_cache[p["block"]]=prose_amounts(p["text"])
                    matches=amount_cache[b["block"]];originals=old_amount_cache[p["block"]]
                    index=next((i for i,m in enumerate(originals) if m["span"][0]==p["span"][0]),None)
                    if index is not None and index<len(matches):
                        m=matches[index]
                        if b["block"] not in period_cache:period_cache[b["block"]]=[dt for dt in periods(b["text"]) if dt["role"]=="data_period"]
                        ps=period_cache[b["block"]]
                        if p.get("period_count"):
                            observed=sorted({x["end"] for x in ps})
                            annotations=list(re.finditer(r"[（(]([^）)]+)[）)]",b["text"][:m["span"][0]]))
                            if annotations:
                                local_periods=sorted({dt["end"] for dt in periods(annotations[-1][1])})
                                if len(local_periods)==p["period_count"]:observed=local_periods
                            period=observed[p["period_index"]] if len(observed)==p["period_count"] else None
                        else:
                            prior=[x for x in ps if x["span"][1]<=m["span"][0]]
                            if p.get("metric_type","literal")!="literal":
                                prior=[x for x in prior if not re.search(r"(?:较|比)$",b["text"][max(0,x["span"][0]-2):x["span"][0]])]
                            period=prior[-1]["end"] if prior else None
                        result["target"]={"block":b["block"],"span":m["span"],"text":m["literal"]}
                        correct=m["unit"]==p["unit"] and m["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) and period==p["period"]
                        result["verdict"]="uncovered" if period is None else "correct" if correct else "missing" if p["action"]=="update" and period==p["old_period"] else "wrong"
        items.append(result)
    counts={k:sum(i["verdict"]==k for i in items) for k in ["correct","missing","wrong","uncovered","unresolved"]}
    return {"version":VERSION,"total":len(items),"covered":sum(counts[k] for k in ["correct","missing","wrong"]),
            **counts,"positions":items,"unresolved_sources":plan.get("unresolved",[])}

def add_sourced_period_band(table,layout,spec,ps,period,patcher,author):
    """Keep the old period intact when only part of a new period is sourced.

    Insert a separate, tracked period band; unsupported new cells stay empty.
    Rejecting revisions restores the original cells, grid and widths. Refuse
    nested/vertically merged tables, conflicting revisions and excessive width.
    """
    from lxml import etree as E
    from .check import resolve_revisions,signature
    grid=table.find(q("tblGrid"))
    if grid is None or grid.find(q("tblGridChange")) is not None:return False
    if any(n.tag in {q("cellIns"),q("cellDel"),q("cellMerge"),q("tcPrChange")} for n in table.iter()):return False
    if any(n is not table for n in table.iter(q("tbl"))):return False
    cols,head_count=numeric_columns(layout,default_scope=spec["scope"],default_unit=spec["unit"])
    if not cols or period in {c["period"] for c in cols.values()}:return False
    latest=max(c["period"] for c in cols.values());band=sorted(c for c in cols if cols[c]["period"]==latest)
    if band!=list(range(band[0],band[-1]+1)):return False
    template_band=list(band)
    sourced_band=[c for c in band if cols[c].get("unit")!="%" or any(p["period"]==period and p["unit"]=="%" and p["expected"] is not None and p.get("source") for p in ps)]
    if len(sourced_band)==1:band=sourced_band
    grid_cols=grid.findall(q("gridCol"));widths=[int(c.get(q("w"),"0")) for c in grid_cols]
    if not widths or any(w<=0 for w in widths):return False
    candidates=[c for c in sorted(cols) if cols[c]["period"]<period]
    at=candidates[0] if candidates else len(widths)
    if at==0 or any(c["col"]<at<c["col"]+c["span"] for row in layout["rows"] for c in row):return False
    for row in layout["rows"]:
        if sum(c["span"] for c in row)!=len(widths) or any(c["vmerge"] and template_band[0]<=c["col"]<=template_band[-1] for c in row):return False
        proto=[c for c in row if any(c["col"]<=col<c["col"]+c["span"] for col in band)]
        if sum(sum(c["col"]<=col<c["col"]+c["span"] for col in band) for c in proto)!=len(band):return False
    if not any(p["expected"] is not None and p.get("source") for p in ps if p["period"]==period):return False
    weights=widths[:at]+[widths[c] for c in band]+widths[at:]
    scale=Decimal(sum(widths))/Decimal(sum(weights));new_widths=[int(Decimal(w)*scale) for w in weights]
    new_widths[-1]+=sum(widths)-sum(new_widths)
    logical_cols={**cols,**{c+len(band):v for c,v in cols.items() if c>=at}}
    for offset,c in enumerate(band):logical_cols[at+offset]=cols[c]
    minimum=[1400]+[600 if logical_cols.get(c,{}).get("unit")=="%" else 1100 for c in range(1,len(weights))]
    remaining=sum(widths)-sum(minimum)
    if remaining<0:return False
    surplus=[max(0,w-m) for w,m in zip(new_widths,minimum)];total_surplus=sum(surplus)
    if not total_surplus:surplus=weights;total_surplus=sum(surplus)
    new_widths=[m+int(Decimal(remaining)*w/total_surplus) for m,w in zip(minimum,surplus)]
    new_widths[-1]+=sum(widths)-sum(new_widths)
    candidate=copy.deepcopy(table);new_grid=candidate.find(q("tblGrid"));snapshot=copy.deepcopy(new_grid)
    for child in list(new_grid):new_grid.remove(child)
    for w in new_widths:E.SubElement(new_grid,q("gridCol"),{q("w"):str(w)})
    E.SubElement(new_grid,q("tblGridChange"),{q("id"):str(patcher.next_id)}).append(snapshot);patcher.next_id+=1
    fields_by_cell={(f["row"],f["cell"]):f for f in fields(layout,default_scope=spec["scope"],default_unit=spec["unit"])}
    for row_info,row in zip(layout["rows"],candidate.findall(q("tr"))):
        original_cells=list(row.findall(q("tc")));new_cells=[]
        for c in row_info:
            span=sum(c["col"]<=col<c["col"]+c["span"] for col in band)
            if not span:continue
            original=original_cells[c["cell"]];cell=copy.deepcopy(original);props=cell.find(q("tcPr"))
            if props is None:props=E.Element(q("tcPr"));cell.insert(0,props)
            span_node=props.find(q("gridSpan"))
            if span==1 and span_node is not None:props.remove(span_node)
            elif span>1:
                if span_node is None:span_node=E.SubElement(props,q("gridSpan"))
                span_node.set(q("val"),str(span))
            E.SubElement(props,q("cellIns"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date});patcher.next_id+=1
            originals=original.findall(q("p"));texts=[paragraph_text(p) for p in originals]
            period_header=account(row_info[0]["text"]) in {"项目","指标","主要财务指标"} and any(periods(x["text"]) for x in row_info[1:])
            if c["row"]>=head_count and not period_header:
                f=fields_by_cell.get((c["row"],c["cell"]))
                matches=[p for p in ps if p["period"]==period and p["expected"] is not None and p.get("source")
                         and f and p["account"]==f["account"] and p["scope"]==f["scope"] and p["unit"]==f["unit"]
                         and (p.get("old") or {}).get("row")==f["row"]]
                texts=[display(matches[0]["expected"],matches[0]["unit"],matches[0]["precision"]) if len(matches)==1 else ""]
            else:
                new_texts=[]
                for text in texts:
                    for dt in reversed(periods(text)):
                        if dt["role"]!="data_period":continue
                        text=text[:dt["span"][0]]+period_text(period,bool(dt["start"] or "年度" in dt["raw"]),spec.get("starts",{}).get(period))+text[dt["span"][1]:]
                    new_texts.append(text)
                texts=new_texts
            for child in list(cell):
                if child.tag!=q("tcPr"):cell.remove(child)
            for index,text in enumerate(texts):
                paragraph=E.SubElement(cell,q("p"));source_p=originals[min(index,len(originals)-1)] if originals else None
                pp=source_p.find(q("pPr")) if source_p is not None else None
                if pp is not None:paragraph.append(copy.deepcopy(pp))
                reference=source_p.find(".//"+q("rPr")) if source_p is not None else None
                if reference is not None:
                    run=E.SubElement(paragraph,q("r"));run.append(copy.deepcopy(reference));E.SubElement(run,q("t")).text=""
                patcher.replace(paragraph,0,0,text)
            new_cells.append(cell)
        insert_index=next((row.index(original_cells[c["cell"]]) for c in row_info if c["col"]>=at),len(row))
        for offset,cell in enumerate(new_cells):row.insert(insert_index+offset,cell)
        logical=0
        for cell in row.findall(q("tc")):
            props=cell.find(q("tcPr"))
            if props is None:props=E.Element(q("tcPr"));cell.insert(0,props)
            span=props.find(q("gridSpan"));span=int(span.get(q("val"))) if span is not None else 1
            old_props=copy.deepcopy(props);tw=props.find(q("tcW"))
            if tw is None:tw=E.SubElement(props,q("tcW"))
            tw.set(q("type"),"dxa");tw.set(q("w"),str(sum(new_widths[logical:logical+span])))
            if props.find(q("cellIns")) is None:
                E.SubElement(props,q("tcPrChange"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date}).append(old_props);patcher.next_id+=1
            logical+=span
    try:
        before=signature(resolve_revisions(copy.deepcopy(table),False,author));after=signature(resolve_revisions(copy.deepcopy(candidate),False,author))
        if before!=after:return False
    except ValueError:return False
    table.getparent().replace(table,candidate)
    return True


def roll_table_periods(root, plan, patcher, author, blocks=None, selection=None):
    body=root.find(q("body"));blocks=blocks if blocks is not None else layout_document(body);matched,cache=selection or select_tables(plan,blocks)
    corrections=[]
    scope_conflicts=source_scope_conflicts(plan,matched,cache)
    for spec in plan.get("tables",[]):
        t=matched.get(spec["id"])
        if t is None or spec["id"] in scope_conflicts:continue
        fs=cache[spec["id"]];old=sorted({f["period"] for f in fs},reverse=True)
        if old==spec["periods"] or len(old)!=len(spec["periods"]):continue
        ps=[p for p in plan["positions"] if p["kind"]=="cell" and p["table"]==spec["id"]]
        if any(p["expected"] is None and p["action"] not in {"retain","retain_absence"} for p in ps):
            table=body[t["block"]];latest=max(old)
            for pe in spec["periods"]:
                if pe in old:continue
                current={**t,"rows":t["rows"] if table is body[t["block"]] and pe==next((period for period in spec["periods"] if period not in old),None) else table_layout(table)}
                if add_sourced_period_band(table,current,spec,ps,pe,patcher,author):
                    corrections.append(f"period-band:{spec['id']}:{pe}");table=body[t["block"]]
                    for idx in range(t["block"]-1,max(-1,t["block"]-8),-1):
                        node=body[idx]
                        if node.tag==q("p") and paragraph_text(node)==t["title"]:
                            raw=paragraph_text(node);new=re.sub(r"(?:最近|近)[一二三四两0-9]+年及一期","相关报告期",raw)
                            for dt in reversed(periods(new)):
                                if dt["end"]==latest:
                                    new=new[:dt["span"][0]]+period_text(max(spec["periods"]),bool(dt["start"]),spec.get("starts",{}).get(max(spec["periods"])))+new[dt["span"][1]:]
                            if new!=raw:try_replace(node,raw,new,patcher,author)
                            break
            continue
        mapping=dict(zip(old,spec["periods"]))
        table=body[t["block"]]
        _,header_count=numeric_columns(t,default_scope=spec["scope"],default_unit=spec["unit"])
        for ri,row in enumerate(table.findall(q("tr"))):
            labels=[paragraph_text(c.find(q("p"))) for c in row.findall(q("tc")) if c.find(q("p")) is not None]
            if ri>=header_count and not (labels and account(labels[0]) in {"项目","主要财务指标","指标"}):continue
            for cell in row.findall(q("tc")):
                for para in cell.findall(q("p")):
                    raw=paragraph_text(para)
                    dates=periods(raw)
                    if len(dates)!=1 or dates[0]["end"] not in mapping:continue
                    d=dates[0];new=mapping[d["end"]]
                    if d["role"]!="data_period":continue
                    if d["end"]==new:continue
                    flow=bool(d["start"] or "年度" in raw or "年1" in raw)
                    replacement=raw[:d["span"][0]]+period_text(new,flow,spec.get("starts",{}).get(new))+raw[d["span"][1]:]
                    if not try_replace(para,raw,replacement,patcher,author):continue
                    corrections.append(f"period:{spec['id']}:{d['end']}:{new}")
        # Restore the baseline's financial caption when a fully resolvable
        # table was renamed as a historical-only table.
        for index in range(t["block"]-1,max(-1,t["block"]-8),-1):
            node=body[index]
            if node.tag==q("p") and paragraph_text(node)==t["title"] and t["title"]!=spec["title"]:
                try_replace(node,t["title"],spec["title"],patcher,author);break
    return corrections

def repair_prose_clauses(root,plan,report,patcher,author):
    """Repair an independently sourced sentence, not every fact in its paragraph."""
    body=root.find(q("body"));groups=defaultdict(list);corrected=[]
    for p in report["positions"]:
        if p["kind"]=="prose" and p.get("target") and p["target"].get("span"):
            groups[p["target"]["block"]].append(p)
    unknown=defaultdict(list)
    for p in plan["positions"]:
        if p.get("block") is not None and p.get("clause_span") and p.get("expected") is None:
            unknown[p["block"]].append(p)
    for bi,ps in groups.items():
        target=body[bi];raw=paragraph_text(target);clauses=defaultdict(list);ops=[];ids=[]
        for p in ps:clauses[clause_span(raw,p["target"]["span"][0])].append(p)
        for (lo,hi),group in clauses.items():
            if all(p["verdict"]=="correct" for p in group):continue
            original_spans={tuple(p.get("clause_span",())) for p in group}
            blocked=[u for x in group for u in unknown[x["block"]] if tuple(u["clause_span"]) in original_spans]
            if blocked:
                series_groups=defaultdict(list)
                for entry in group:series_groups[tuple(entry.get("group") or ())].append(entry)
                changes=[];local_ids=[]
                # Keep an unknown series' original periods explicit when its
                # neighbour acquires a new period; relative report wording alone
                # would otherwise make its old values look like current values.
                unknown_groups=defaultdict(list)
                for entry in blocked:unknown_groups[tuple(entry.get("group") or ())].append(entry)
                for entries in unknown_groups.values():
                    if not entries or not all(e.get("implicit_periods") and e.get("source_periods") for e in entries):continue
                    first=min(entries,key=lambda e:e["span"][0]);dates=first["source_periods"]
                    known=next((e for e in group if e["block"]==first["block"]),None)
                    if not known:continue
                    original_amounts=prose_amounts(first["text"]);index=next((i for i,m in enumerate(original_amounts) if m["span"][0]==first["span"][0]),None)
                    observed_amounts=prose_amounts(raw)
                    if index is None or index>=len(observed_amounts):continue
                    original=original_amounts[index];actual=observed_amounts[index]
                    if actual["value"]!=original["value"] or actual["unit"]!=original["unit"]:continue
                    old_ends=set(dates)
                    if any(dt["end"] in set(first.get("target_periods") or ())-old_ends for dt in periods(raw[lo:hi])):continue
                    offset=actual["span"][0]
                    label=reference_account(first["account"])
                    aliases=[a for a in {*ALIASES,label} if account(a)==label]
                    labels=list(re.finditer("|".join(re.escape(a) for a in sorted(aliases,key=len,reverse=True)),raw[lo:offset]))
                    if not labels:continue
                    at=lo+labels[-1].end();flow=label in FLOW or label.endswith(("收入","成本"))
                    text="（"+"、".join(period_text(pe,flow,first.get("source_starts",{}).get(pe)) for pe in dates)+"）"
                    if text not in raw[at:offset]:changes.append((at-lo,at-lo,text))
                # A known series can have its own explicit dates while an unknown
                # series in the same sentence keeps the original report dates.
                for entries in series_groups.values():
                    if len(entries)<2 or not all(e.get("implicit_periods") and e.get("expected") is not None and e["target"].get("span") for e in entries):continue
                    if any(tuple(u.get("group") or ())==tuple(entries[0].get("group") or ()) for u in blocked):continue
                    first=min(entries,key=lambda e:e["target"]["span"][0]);offset=first["target"]["span"][0]
                    aliases=[a for a in {*ALIASES,reference_account(first["account"])} if account(a)==reference_account(first["account"])]
                    labels=list(re.finditer("|".join(re.escape(a) for a in sorted(aliases,key=len,reverse=True)),raw[lo:offset]))
                    if not labels:continue
                    at=lo+labels[-1].end();dates=first.get("target_periods") or []
                    if not dates:continue
                    text="（"+"、".join(period_text(pe,all(e.get("start") for e in entries),next((e.get("start") for e in entries if e["period"]==pe),None)) for pe in dates)+"）"
                    if text not in raw[at:offset]:changes.append((at-lo,at-lo,text))
                    for entry in entries:
                        start,end=entry["target"]["span"]
                        changes.append((start-lo,end-lo,display(entry["expected"],entry["unit"],entry["precision"])+(entry["unit"] if entry.get("unit_suffix",True) else "")))
                    local_ids.extend(e["id"] for e in entries if e["verdict"]!="correct")
                if changes:
                    clause=raw[lo:hi]
                    for start,end,text in sorted(set(changes),reverse=True):clause=clause[:start]+text+clause[end:]
                    ops.append((lo,hi,clause));ids.extend(local_ids)
                continue
            if any(p["expected"] is None or p["target"].get("whole_prose") for p in group):continue
            period_map=defaultdict(set)
            changes=[]
            for p in group:
                if p.get("old_period"):period_map[p["old_period"]].add(p["period"])
                start,end=p["target"]["span"]
                changes.append((start-lo,end-lo,display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")))
            if any(len(v)>1 for v in period_map.values()):continue
            clause=raw[lo:hi];prefix=None
            implicit=[p for p in group if p.get("implicit_periods")]
            if implicit:
                sequences={tuple(p.get("target_periods") or ()) for p in implicit}
                if len(sequences)!=1:continue
                dates=next(iter(sequences));flow=all(p["start"] is not None for p in implicit)
                match=REPORT_RELATIVE.search(clause) or re.search(r"20\d{2}[-—–]20\d{2}年度(?:及|和|、)20\d{2}年\d{1,2}[-—–]\d{1,2}月",clause)
                if match:
                    prefix=(match.start(),match.end(),"、".join(period_text(pe,flow,next((p.get("start") for p in implicit if p["period"]==pe),None)) for pe in dates))
                    changes.append(prefix)
            for dt in periods(clause):
                if dt["role"]!="data_period":continue
                if prefix and prefix[0]<=dt["span"][0]<prefix[1]:continue
                desired=period_map.get(dt["end"])
                if desired and next(iter(desired))!=dt["end"]:
                    changes.append((*dt["span"],period_text(next(iter(desired)),bool(dt["start"] or "年度" in dt["raw"]),next((p.get("start") for p in group if p["period"]==next(iter(desired))),None))))
            changes=sorted(changes,reverse=True)
            if any(changes[i][0]<changes[i+1][1] for i in range(len(changes)-1)):continue
            for start,end,value in changes:clause=clause[:start]+value+clause[end:]
            ops.append((lo,hi,clause));ids.extend(p["id"] for p in group if p["verdict"]!="correct")
        for lo,hi,value in sorted(ops,reverse=True):raw=raw[:lo]+value+raw[hi:]
        if ops and try_replace(target,paragraph_text(target),raw,patcher,author):corrected.extend(ids)
    return corrected


def minimal_fact_sentence(position):
    period=period_text(position["period"],bool(position.get("start")),position.get("start"))
    prefix=("" if position.get("start") else "截至")+period+"，发行人"+("母公司" if position["scope"]=="parent" else "合并")
    name=reference_account(position["account"])
    extent=(position.get("basis") or {}).get("range")
    qualifier={"interest_bearing":"有息部分","restricted":"受限部分","finance_lease":"融资租赁部分","excluding_special":"不含专项应付款部分","including_special":"含专项应付款部分"}.get(extent,"")
    value=display(position["expected"],position["unit"],position["precision"])+position["unit"]
    metric=position.get("metric_type","literal")
    if metric in {"difference","decrease","growth","decline"}:
        comparison=period_text(position["comparison_period"],bool(position.get("start")))
        label={"difference":"增加","decrease":"减少","growth":"增幅为","decline":"降幅为"}[metric]
        return prefix+name+qualifier+"较"+comparison+label+value+"。"
    if position["kind"]=="disclosure" and name!=position["context_account"]:
        name=position["context_account"]+"中"+name
    return prefix+name+qualifier+"为"+value+"。"


def repair_missing_facts(root,plan,report,patcher,author):
    from lxml import etree as E
    body=root.find(q("body"));corrected=[]
    independent_amounts=defaultdict(list)
    accounts={p["account"] for p in plan["positions"] if p["kind"]=="prose"}
    for position in report["positions"]:
        target=position.get("target") or {}
        if position["kind"]!="prose" or position["verdict"]!="wrong" or not target.get("span") or position.get("expected") is None or not position.get("source"):continue
        independent_amounts[target["block"]].append(position)
    for block,positions in independent_amounts.items():
        node=body[block];raw=paragraph_text(node);references=narrative_references(raw,accounts);operations=[];ids=[]
        for position in positions:
            target=position["target"]
            proof=[ref for ref in references if ref["span"]==target["span"] and ref["account"]==reference_account(position["account"]) and
                   ref["period"]==position["period"] and ref["unit"]==position["unit"] and ref.get("metric_type","literal")==position.get("metric_type","literal")]
            if len(proof)!=1:continue
            lo,hi=target["span"]
            operations.append((lo,hi,display(position["expected"],position["unit"],position["precision"])+(position["unit"] if position.get("unit_suffix",True) else "")))
            ids.append(position["id"])
        operations=sorted(set(operations),reverse=True)
        if any(operations[i][0]<operations[i+1][1] for i in range(len(operations)-1)):continue
        for lo,hi,replacement in operations:raw=raw[:lo]+replacement+raw[hi:]
        if operations and try_replace(node,paragraph_text(node),raw,patcher,author):corrected.extend(ids)
    # Prose supplements stay in their uniquely established paragraph; no text
    # is appended to an arbitrary chapter when alignment is ambiguous.
    for position in report["positions"]:
        if position["kind"]!="prose" or position["verdict"]!="uncovered" or not position.get("target") or not position["target"].get("anchor_only") or position.get("expected") is None or not position.get("source"):continue
        node=body[position["target"]["block"]];raw=paragraph_text(node)
        sentence=minimal_fact_sentence(position)
        if sentence in raw:continue  # no accumulating supplements for an unlocated requirement
        if try_replace(node,raw,raw+sentence,patcher,author):corrected.append(position["id"])
    blocks=layout_document(body);anchors={};anchor_nodes={b["block"]:body[b["block"]] for b in blocks if b["kind"]=="p"}
    for position in report["positions"]:
        if position["kind"]!="disclosure" or position["verdict"]!="missing" or position.get("expected") is None:continue
        candidates=[b for b in blocks if b["kind"]=="p" and b.get("section")==position.get("section") and
                    (b["text"]==position["anchor_text"] or len(b["text"])<80 and "。" not in b["text"] and caption_account(b["text"])==position["context_account"])]
        exact=[b for b in candidates if b["text"]==position["anchor_text"]]
        if exact:candidates=exact
        if len(candidates)!=1:continue
        anchor=anchors.get(candidates[0]["block"],anchor_nodes[candidates[0]["block"]])
        node=E.Element(q("p"));props=E.SubElement(node,q("pPr"));rprops=E.SubElement(props,q("rPr"))
        E.SubElement(rprops,q("ins"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date});patcher.next_id+=1
        origin=anchor_nodes[candidates[0]["block"]].get("data-bb-guard-origin")
        if origin is not None:node.set("data-bb-guard-owner",origin)
        patcher.replace(node,0,0,minimal_fact_sentence(position))
        anchor.addnext(node);anchors[candidates[0]["block"]]=node;corrected.append(position["id"])
    return corrected


def _repair_document(root, plan, author, initial_blocks=None, initial_report=None):
    patcher=Patcher(root,True,author)
    body=root.find(q("body"));blocks=initial_blocks if initial_blocks is not None else layout_document(body);selection=select_tables(plan,blocks)
    row_cache={body[b["block"]]:b["rows"] for b in blocks if b["kind"]=="t"}
    corrected=roll_table_periods(root,plan,patcher,author,blocks,selection)
    if corrected:
        changed={int(item.split(":")[1]) for item in corrected}
        for identity in changed:
            table=selection[0].get(identity)
            if table:row_cache.pop(body[table["block"]],None)
        blocks=layout_document(body,table_rows=row_cache);selection=None
        row_cache={body[b["block"]]:b["rows"] for b in blocks if b["kind"]=="t"}
    result=audit(plan,blocks,selection) if corrected or initial_report is None else copy.deepcopy(initial_report)
    local=repair_prose_clauses(root,plan,result,patcher,author)
    if local:
        corrected.extend(local)
        updated=[{**b,"text":paragraph_text(body[b["block"]])} if b["kind"]=="p" else b for b in blocks]
        prose_plan={**plan,"tables":[],"positions":[p for p in plan["positions"] if p["kind"]=="prose"]}
        refreshed={p["id"]:p for p in audit(prose_plan,updated)["positions"]}
        result["positions"]=[refreshed.get(p["id"],p) for p in result["positions"]]
    inserts=defaultdict(list);paragraphs=defaultdict(list)
    for p in result["positions"]:
        if p["kind"]=="prose":paragraphs[p["block"]].append(p)
    for group in paragraphs.values():
        targets={p["target"]["block"] for p in group if p["target"]}
        if len(targets)!=1 or any(p["expected"] is None for p in group):continue
        target=body[next(iter(targets))]
        if any(p["verdict"] in {"uncovered","unresolved"} for p in group):
            # Restore only a lost, fully sourced financial clause at its unique
            # original paragraph anchor. Other model prose remains untouched.
            missing=[p for p in group if p["verdict"]=="uncovered"]
            found=[p for p in group if p["verdict"]!="uncovered"]
            if not missing or any(p["action"]!="update" or not p["source"] for p in group):continue
            raw=paragraph_text(target)
            if len(missing)==1 and missing[0]["account"].endswith("/占资产总计比例") and len(found)==1 and found[0]["verdict"]=="correct":
                first,last=found[0],missing[0]
                prefix=last["text"][first["span"][1]:last["span"][0]]
                if not re.fullmatch(r"[，,、\s]*占[^。；;\d]{1,30}",prefix):continue
                value=display(last["expected"],last["unit"],last["precision"])+last["unit"]
                offset=first["target"]["span"][1]
                if prefix+value in raw[offset:]:continue
                if not try_replace(target,raw,raw[:offset]+prefix+value+raw[offset:],patcher,author):continue
                corrected.append(last["id"]);continue
            if found:continue
            clause=group[0]["text"][:max(p["span"][1] for p in group)]
            if len(clause)>500 or not periods(clause):continue
            changes=[(*p["span"],display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")) for p in group]
            mapping={p["old_period"]:p["period"] for p in group if p["old_period"]}
            for d in periods(clause):
                if d["role"]!="data_period":continue
                if d["end"] in mapping:changes.append((*d["span"],period_text(mapping[d["end"]],bool(d["start"] or "年度" in d["raw"]),next((p.get("start") for p in group if p["old_period"]==d["end"] and p.get("start")),None))))
            for lo,hi,value in sorted(changes,reverse=True):clause=clause[:lo]+value+clause[hi:]
            clause=re.sub(r"^\s*\d+[、.]","",clause).rstrip("，,")+"。"
            if clause in raw:continue
            if not try_replace(target,raw,raw+clause,patcher,author):continue
            corrected.extend(p["id"] for p in missing);continue
        if all(p["verdict"]=="correct" for p in group):continue
        source=paragraph_text(target);operations=[]
        if any(p["target"].get("whole_prose") for p in group):continue
        period_map=defaultdict(set)
        for p in group:
            literal=display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")
            operations.append((*p["target"]["span"],literal))
            if p["old_period"]:period_map[p["old_period"]].add(p["period"])
        if any(len(v)>1 for v in period_map.values()):continue
        for d in periods(source):
            if d["role"]!="data_period":continue
            if not any(clause_span(source,p["target"]["span"][0])==clause_span(source,d["span"][0]) for p in group):continue
            desired=period_map.get(d["end"])
            if desired and next(iter(desired))!=d["end"]:
                operations.append((*d["span"],period_text(next(iter(desired)),bool(d["start"] or "年度" in d["raw"]),next((p.get("start") for p in group if p["period"]==next(iter(desired)) and p.get("start")),None))))
        for start,end,value in sorted(operations,reverse=True):source=source[:start]+value+source[end:]
        if not try_replace(target,paragraph_text(target),source,patcher,author):continue
        corrected.extend(p["id"] for p in group if p["verdict"]!="correct")
    for p in result["positions"]:
        target=p["target"]
        if p["kind"]!="cell" or p["verdict"] not in {"missing","wrong"} or not target:continue
        if target.get("insert"):inserts[(target["block"],p["account"])].append(p);continue
        table=body[target["block"]];row_cache.pop(table,None);cell=table.findall(q("tr"))[target["row"]].findall(q("tc"))[target["cell"]]
        ps=cell.findall(q("p"))
        if len(ps)!=1:continue
        new=display(p["expected"],p["unit"],p["precision"]) if p["expected"] is not None else (p.get("old") or {}).get("text","")
        if try_replace(ps[0],target["text"],new,patcher,author):corrected.append(p["id"])
    # Partial values remain unresolved and are visibly qualified in the cell.
    # The final audit never counts them as corrected facts or source literals.
    for position in result["positions"]:
        target = position.get("target")
        if not position.get("partial_calculation") or position.get("expected") is not None or not target or position.get("partial_written"):
            continue
        if target.get("insert") or "cell" not in target:
            continue
        table = body[target["block"]]
        cell = table.findall(q("tr"))[target["row"]].findall(q("tc"))[target["cell"]]
        paragraphs_in_cell = cell.findall(q("p"))
        if len(paragraphs_in_cell) == 1 and try_replace(paragraphs_in_cell[0], target["text"], partial_formula_text(position), patcher, author):
            row_cache.pop(table, None)
            corrected.append(position["id"])
    from lxml import etree as E
    for (bi,a),items in inserts.items():
        table=body[bi];row_cache.pop(table,None);layout=next(t for t in blocks if t["block"]==bi)
        cols,_=numeric_columns(layout,default_scope=items[0]["scope"],default_unit=items[0]["unit"])
        template=next((r for r in reversed(table.findall(q("tr")))
                       if len(r.findall(q("tc")))==len(cols)+1 and r.find(q("trPr")+"/"+q("del")) is None
                       and not re.search(r"合计|总计",paragraph_text(r.find(q("tc")+"/"+q("p")))) ),None)
        if template is None:
            template=next((r for r in reversed(table.findall(q("tr"))) if len(r.findall(q("tc")))==len(cols)+1
                and r.find(q("trPr")+"/"+q("del")) is None and any(decimal(paragraph_text(c.find(q("p")))) is not None for c in r.findall(q("tc"))[1:])),None)
        if template is None:continue
        data=table_layout(template.getparent())
        cells_in_template=next((r for r in data if r and r[0]["row"]==table.findall(q("tr")).index(template)),[])
        if any(c["span"]!=1 or c["vmerge"] for c in cells_in_template):continue
        row=copy.deepcopy(template)
        for cell in row.findall(q("tc")):
            source_p=cell.find(q("p"));props=copy.deepcopy(source_p.find(q("pPr"))) if source_p is not None and source_p.find(q("pPr")) is not None else None
            reference=source_p.find(".//"+q("rPr")) if source_p is not None else None
            for n in list(cell):
                if n.tag!=q("tcPr"):cell.remove(n)
            pp=E.SubElement(cell,q("p"))
            if props is not None:pp.append(props)
            run=E.SubElement(pp,q("r"))
            if reference is not None:run.append(copy.deepcopy(reference))
            E.SubElement(run,q("t")).text=""
        cs=row.findall(q("tc"));patcher.replace(cs[0].find(q("p")),0,0,items[0]["label"])
        for i,col in enumerate(sorted(cols),1):
            match=next((x for x in items if x["period"]==cols[col]["period"] and x["unit"]==(cols[col].get("unit") or items[0]["unit"])),None)
            if match and match["expected"] is not None:patcher.replace(cs[i].find(q("p")),0,0,display(match["expected"],match["unit"],match["precision"]))
        props=row.find(q("trPr"))
        if props is None:props=E.Element(q("trPr"));row.insert(0,props)
        for old_marker in list(props):
            if old_marker.tag in {q("ins"),q("del"),q("tblHeader")}:props.remove(old_marker)
        E.SubElement(props,q("ins"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date});patcher.next_id+=1
        # Follow the trusted source row order when it has a matching neighbour.
        f=items[0].get("source") or {};next_rows=[]
        row_labels=defaultdict(list)
        for rr in table_layout(table):
            if rr:row_labels[account(rr[0]["text"])].append(rr[0]["row"])
        for fact in plan.get("source_facts",[]):
            if (fact["scope"]==items[0]["scope"] and fact["period"]==items[0]["period"]
                and fact["source"]==f.get("source") and fact.get("table_context")==f.get("table_context")
                and fact.get("order",-1)>f.get("order",10**9)):
                next_rows.extend((fact["order"],ri) for ri in row_labels.get(fact["account"],[]))
        if next_rows:
            _,ri=min(next_rows);table.insert(table.index(table.findall(q("tr"))[ri]),row)
        else:table.append(row)
        corrected.extend(p["id"] for p in items)
    final=audit(plan,layout_document(body,table_rows=row_cache)) if corrected else result
    supplements=repair_missing_facts(root,plan,final,patcher,author)
    if supplements:
        corrected.extend(supplements);final=audit(plan,layout_document(body))
    final["corrected"]=corrected
    return final

def independent_plan(plan):
    """Rebind direct requirements to immutable extracted evidence, never expected.

    Legacy plans retain their bytes. The adaptation is explicit and records
    unsupported evidence rather than treating an unknown range as a wildcard.
    """
    trusted=copy.deepcopy(plan);rejected=[]
    indexed=defaultdict(list)
    for record in plan.get("source_facts",[]):
        indexed[(record.get("scope"),record.get("period"),record.get("account"))].append(record)
    for p in trusted.get("positions",[]):
        if p.get("partial_calculation"):
            independently_derived = partial_formula_fact(indexed, (p.get("scope"), p.get("period"), p.get("account"),
                                                        p.get("start"), p.get("unit"), p.get("basis")),
                                                        plan.get("formula_definitions", []))
            if p.get("expected") is not None or independently_derived != p["partial_calculation"]:
                rejected.append({"id": p["id"], "reason": "independent_partial_formula_disagrees"})
                p.pop("partial_calculation", None)
                p.update(expected=None, action="unresolved", reason="independent_partial_formula_disagrees")
        if p.get("action") not in {"update","insert"} or p.get("expected") is None:continue
        source=p.get("source") or {}
        if source.get("calculation"):
            calculation=source.get("calculation",{})
            independently_derived=compose_maturity_facts(indexed,p.get("scope"),p.get("period"),source["composition_business"]) if source.get("composition_business") else derived_fact(indexed,calculation.get("operator"),calculation.get("dependencies",[]),plan.get("formula_definitions",[]))
            if source.get("composition_business") and ((p.get("basis") or {}).get("range")!="finance_lease" or (p.get("basis") or {}).get("maturity")!="unclassified"):
                independently_derived=None
            if independently_derived is None or Decimal(independently_derived["value"])!=Decimal(p["expected"]):
                rejected.append({"id":p["id"],"reason":"independent_derivation_disagrees"})
                p.update(expected=None,action="unresolved",reason="independent_derivation_disagrees")
            continue
        if source.get("source") in {"project_formula","composition_ratio","narrative_ratio"}:
            if source.get("segment_calculation"):
                definition=source["segment_calculation"]
                rev=unique_fact(indexed,(p["scope"],p["period"],definition["revenue"],p.get("start")))
                cost=unique_fact(indexed,(p["scope"],p["period"],definition["cost"],p.get("start")))
                value=Decimal(rev["value"])-Decimal(cost["value"]) if rev and cost else None
                if value is not None and definition["margin"]:value=value/Decimal(rev["value"])*100 if Decimal(rev["value"]) else None
                if value is None or value!=Decimal(p["expected"]):
                    rejected.append({"id":p["id"],"reason":"independent_segment_formula_disagrees"})
                    p.update(expected=None,action="unresolved",reason="independent_segment_formula_disagrees")
                continue
            if source.get("source")=="project_formula" and source.get("dependencies"):
                expression=source.get("location")
                allowed=plan.get("formula_definitions",[])+[a+"="+v for a,v in DEFAULT_FORMULAS.items()]
                independently_derived=formula_fact(indexed,(p.get("scope"),p.get("period"),source.get("formula_account",p["account"]),p.get("start"),p.get("unit")),allowed) if expression in allowed else None
                if independently_derived is None or Decimal(independently_derived["value"])!=Decimal(p["expected"]):
                    rejected.append({"id":p["id"],"reason":"independent_formula_disagrees"})
                    p.update(expected=None,action="unresolved",reason="independent_formula_disagrees")
            continue
        evidence=unique_fact(indexed,(p.get("scope"),p.get("period"),p.get("account"),p.get("start"),p.get("unit"),p.get("basis")))
        if evidence is None or Decimal(evidence["value"])!=Decimal(p["expected"]):
            rejected.append({"id":p["id"],"reason":"independent_source_disagrees"})
            p.update(expected=None,action="unresolved",reason="independent_source_disagrees")
    return trusted,rejected


def relation_failures(blocks):
    """Only complete, explicitly applicable statement identities are summed."""
    failures={}
    relations=[("资产总计",("负债合计","所有者权益合计")),
               ("净利润",("归属于母公司所有者的净利润","少数股东损益")),
               ("净利润",("持续经营净利润","终止经营净利润"))]
    for table in (b for b in blocks if b["kind"]=="t" and b["family"] in {"balance","income"}):
        groups=defaultdict(dict)
        for field in fields(table,default_scope=table.get("scope"),default_unit=table.get("unit")):
            if field["value"] is not None:
                groups[(field.get("scope"),field["period"],field.get("start"))].setdefault(field["account"],[]).append(field)
        for basis,entries in groups.items():
            for total,members in relations:
                if not all(len(entries.get(a,[]))==1 for a in (total,*members)):continue
                terms=[entries[a][0] for a in (total,*members)]
                tolerance=sum((SCALES[f["unit"]]*Decimal(1).scaleb(-f["precision"])/2 for f in terms),Decimal(0))
                if abs(Decimal(terms[0]["value"])-sum((Decimal(f["value"]) for f in terms[1:]),Decimal(0)))>tolerance:
                    failures[(table["block"],basis,total)]=abs(Decimal(terms[0]["value"])-sum((Decimal(f["value"]) for f in terms[1:]),Decimal(0)))
    return failures


def repair_document(root, plan, author):
    """Stage host changes and reject groups that introduce a proven regression."""
    trusted,rejected=independent_plan(plan)
    original_blocks=layout_document(root.find(q("body")))
    before=audit(trusted,original_blocks)
    candidate=copy.deepcopy(root)
    for index,node in enumerate(candidate.find(q("body"))):node.set("data-bb-guard-origin",str(index))
    report=_repair_document(candidate,trusted,author,original_blocks,before)
    old_body=root.find(q("body"));new_body=candidate.find(q("body"))
    staged_origins={int(node.get("data-bb-guard-origin")):node for node in new_body if node.get("data-bb-guard-origin") is not None}
    def origin_of(block):
        node=new_body[block];value=node.get("data-bb-guard-origin",node.get("data-bb-guard-owner"))
        return int(value) if value is not None else None
    candidate_blocks=layout_document(candidate.find(q("body")))
    after=audit(trusted,candidate_blocks)
    previously_correct={p["id"]:p for p in before["positions"] if p["verdict"]=="correct"}
    rollback=set()
    for p in after["positions"]:
        if p["id"] in previously_correct and p["verdict"]!="correct":
            target=(previously_correct[p["id"]].get("target") or {})
            if p["kind"]=="prose" and target.get("span") and "block" in target:
                original_text=next((b["text"] for b in original_blocks if b["block"]==target["block"]),"")
                lo,hi=clause_span(original_text,target["span"][0]);clause=original_text[lo:hi]
                current=paragraph_text(staged_origins[target["block"]]) if target["block"] in staged_origins else ""
                if clause and current.count(clause)==1:continue  # unchanged proven fact; shape matching alone was lost
            if "block" in target:rollback.add(target["block"])
    prior_relations=relation_failures(original_blocks)
    for key,delta in relation_failures(candidate_blocks).items():
        origin=origin_of(key[0])
        if origin is not None and delta>prior_relations.get((origin,*key[1:]),Decimal(0)):rollback.add(origin)
    try:
        from .financial_relations import introduced_violations
    except ImportError:
        from financial_relations import introduced_violations
    original_tables={b["block"]:b for b in original_blocks if b["kind"]=="t"}
    independent_relations=[];relation_count=0
    for table in (b for b in candidate_blocks if b["kind"]=="t"):
        origin=origin_of(table["block"])
        if origin not in original_tables:continue
        violations,count=introduced_violations(original_tables[origin],table,sys.modules[__name__]);relation_count+=count
        if violations:
            rollback.add(origin)
            independent_relations.extend({"block":origin,**violation} for violation in violations)
    if rollback and not all(index in staged_origins for index in rollback):
        new_body=copy.deepcopy(old_body);rollback=set(range(len(old_body)))
    else:
        for node in list(new_body):
            owner=node.get("data-bb-guard-owner")
            if owner is not None and int(owner) in rollback:new_body.remove(node)
        for bi in rollback:new_body.replace(staged_origins[bi],copy.deepcopy(old_body[bi]))
    for node in new_body:
        node.attrib.pop("data-bb-guard-origin",None);node.attrib.pop("data-bb-guard-owner",None)
    # Keep the original body object: callers such as python-docx cache it.
    for node in list(old_body):old_body.remove(node)
    for node in list(new_body):old_body.append(node)
    final=audit(trusted,layout_document(root.find(q("body")))) if rollback else after
    before_verdicts={p["id"]:p["verdict"] for p in before["positions"]}
    final["corrected"]=[p["id"] for p in final["positions"] if p["verdict"]=="correct" and before_verdicts.get(p["id"])!="correct"]
    final["write_guard"]={"version":"financial-write-guard-v1","rejected":rejected,
                          "rolled_back_blocks":sorted(rollback),"attempted":report.get("corrected",[]),
                          "independent_relation_count":relation_count,"relation_violations":independent_relations}
    return final


def summary(report):
    return {"version":"direct-financial-v1","status":"mismatch" if report["missing"]+report["wrong"] else
            "not_checked" if not report["total"] or report["uncovered"]+report["unresolved"] or report["unresolved_sources"] else "passed",
            "compared":report["covered"],"coverage":{k:report[k] for k in ["total","covered","correct","missing","wrong","uncovered","unresolved"]},
            "issues":[{"code":"FINANCIAL_"+p["verdict"].upper(),"position_id":p["id"],"metric":p["account"],
                       "scope":p.get("scope") or "unresolved","period":p.get("period") or "unresolved","reason":p.get("reason") or p["verdict"]} for p in report["positions"] if p["verdict"]!="correct"][:100],
            "unchecked":(["financial_scope_source_conflict"] if any(p.get("reason")=="financial_scope_source_conflict" for p in report["positions"]) else [])+\
                (["financial_occurrences_uncovered"] if report["uncovered"] else [])+\
                (["financial_occurrences_unresolved"] if report["unresolved"] else [])+report.get("unresolved_sources",[])[:97],
            "corrected":len(report.get("corrected",[])),
            **({"artifact_sha256":report["final_artifact_sha256"],"accepted_view_sha256":report["accepted_view_sha256"]} if report.get("final_artifact_sha256") else {})}
