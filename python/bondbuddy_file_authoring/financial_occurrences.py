"""Financial occurrences frozen from the baseline before model editing.

Only Word/Excel literals are used. Matches require entity, scope, period and
account identity. The source inventory, not the model's edits, owns coverage.
This module is copied into the direct workspace with word_patch.py.
"""
from __future__ import annotations
import calendar
import copy
import hashlib
import json
import re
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
    "机械设备":"机器设备",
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
    "持续经营净利润", "终止经营净利润"}
DEFAULT_FORMULAS={"资产负债率":"负债合计/资产总计*100",
                  "流动比率":"流动资产合计/流动负债合计",
                  "应付债券占非流动负债比例":"应付债券/非流动负债合计*100"}
FLOW = {"净利润", "营业收入", "营业总收入", "营业总成本", "营业成本", "利润总额", "营业利润",
        "经营活动产生的现金流量净额", "营业外支出", "销售费用", "管理费用", "财务费用",
        "投资收益", "归属于母公司所有者的净利润", "其他综合收益的税后净额", "综合收益总额",
        "折旧", "无形资产摊销", "长期待摊费用摊销", "利息支出", "EBITDA", "营业毛利率",
        "EBITDA利息保障倍数"}
RATIOS = {"资产负债率", "流动比率", "速动比率", "营业毛利率", "债务资本比率",
          "EBITDA利息保障倍数", "应付债券占非流动负债比例"}

def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))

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
        result.append({"end": end, "start": f"{m[1]}-{int(m[2] or 1):02d}-01" if m[2] else None,
                       "raw": m[0], "span": [m.start(), m.end()]})
    return result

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
    return "analysis:" + re.sub(r"表\d+[—-]\d+|20\d{2}年.*?(?:末|月|度)|最近[一二三四两\d]+年及一期|发行人|单位.*", "", c)[-80:]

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

def layout_document(body, headers="", issuer=""):
    """Called on the already parsed XML during indexing/acceptance."""
    blocks = []; preceding = []; current_scope = None; current_unit = None; external = False; section = "front"
    for bi, node in enumerate(body):
        if node.tag == q("p"):
            text = paragraph_text(node)
            if text.strip():
                if unit(text):current_unit=unit(text)
                if re.match(r"第[一二三四五六七八九十]+[章节]", compact(text)):
                    current_scope = None
                    section = compact(text)
                    external = "增信" in text or "担保人" in text
                if compact(text) in {"重大事项提示", "风险提示及说明", "释义"}:
                    section = compact(text)
                if len(text) < 150 and scope(text):
                    current_scope = scope(text)
                elif len(text)<110 and "。" not in text and re.search(r"财务数据和财务指标|资产结构|负债结构|财务分析|偿债能力|盈利能力",text):
                    current_scope = None
                preceding = (preceding + [text])[-8:]
            blocks.append({"kind": "p", "block": bi, "text": text,
                           "scope": current_scope, "external": external, "section": section})
        elif node.tag == q("tbl"):
            title = next((s for s in reversed(preceding) if len(s) < 110 and "。" not in s and
                          re.search(r"表\d+|^表[:：]|资产负债表|利润表|现金流量|固定资产|在建工程|无形资产|存货|负债结构|财务指标|偿债能力|长期待摊|应收|应付|预付|货币资金|递延|税费|借款|营业收入|营业成本|管理费用|财务费用|投资收益|实收资本|资本公积|盈余公积", s)), "")
            leading=" ".join(c["text"] for row in table_layout(node)[:5] for c in row)
            if unit(leading):current_unit=unit(leading)
            context = " ".join(preceding[-5:]) + " " + headers
            blocks.append({"kind": "t", "block": bi, "title": title, "context": context,
                           "family": family(title), "unit":current_unit, "scope": scope(title) or ("consolidated" if "发行人" in title else current_scope),
                           "external": external, "section":section, "rows": table_layout(node)})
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
                    elif re.fullmatch(r"本期(?:金额|余额|数|发生额)?|本年(?:金额|发生额)?|期末(?:余额|账面价值)?", c):
                        dest["period"] = default_period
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
    section = ""
    split_payable = any(row and account(row[0]["text"])=="专项应付款" for row in table["rows"])
    for row in table["rows"][count:]:
        if not row:
            continue
        label = row[0]["text"]; a = account(label)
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
            key = (cat + "/" + a) if cat and a!="合计" else cat or a
            if cat and ("合计" in a or "账面价值" in label):
                key = cat
            if cat in {"固定资产","无形资产"} and section and section!="book":
                key += "/" + section
            if split_payable:
                key = "长期应付款/明细/" + a if a!="合计" else "长期应付款"
            if (source or table["family"] in {"balance","income","cash"}) and a not in PRIMARY_ACCOUNTS and not cat and not split_payable and a not in {"折旧","无形资产摊销","长期待摊费用摊销","利息支出"}:
                key = table["family"] + "/" + a
            values.append({**cell, **col, "account": key, "label": label,
                           "value": str(value * SCALES[col["unit"]]) if value is not None else None,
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
    facts = defaultdict(list); unresolved = []
    for layout in layouts:
        if not layout.get("financial"):
            continue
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
                    continue
                priority = 100 if is_main else 80 if f["account"] in {"折旧","无形资产摊销","长期待摊费用摊销"} and re.search(r"现金流量.*补充|净利润调节",table["title"]+table["context"]) else 50
                key = (f["scope"], f["period"], f["account"])
                if layout.get("sheet"):
                    from openpyxl.utils import get_column_letter
                    from urllib.parse import quote
                    location=f"xlsx/{quote(layout['sheet'],safe='')}/{get_column_letter(f['cell']+1)}{f['row']+1}"
                else:location=f"docx/t/{table['block']}/{f['row']}/{f['cell']}"
                extracted+=1
                facts[key].append({"value": f["value"], "priority": priority, "source": layout["file"],
                                   "family": table["family"],
                                   "reported_topline":table["family"]=="income" and f["account"]=="营业收入" and bool(re.match(r"^一[、.]",compact(f["label"]))) and not (income_prefix & {"营业总收入","已赚保费","手续费及佣金收入","利息收入"}),
                                   "start":(f.get("start") or (f["period"][:4]+table_start[4:] if table_start and table_period and f["period"][4:]==table_period[4:] else f["period"][:4]+"-01-01")) if f["account"] in FLOW or table["family"] in {"income","cash"} else None, "order":f["row"], "table_context":layout.get("sheet",str(table["block"])), "location": location})
        if not extracted:unresolved.append(layout["file"]+":financial_facts_unavailable")
    return facts, unresolved

def unique_fact(facts, key):
    records = facts.get(tuple(key[:3]), [])
    expected_start=key[3] if len(key)>3 else key[1][:4]+"-01-01" if key[2] in FLOW and key[1] else None
    if expected_start:
        records=[r for r in records if r.get("start") in {None,expected_start}]
    if not records:
        return None
    records = [r for r in records if r["priority"] == max(x["priority"] for x in records)]
    if len({Decimal(r["value"]) for r in records}) != 1:
        return None
    return records[0]

def formula_fact(facts, key, formulas, seen=None):
    found=unique_fact(facts,key)
    if found:return found
    if facts.get(tuple(key[:3])):return None  # Conflicting literals must never be bypassed by a formula.
    s,p,a=key[:3];seen=set(seen or ())
    if a in seen:return None
    seen.add(a)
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
    names={};pieces=[]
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
        return {"value":str(value),"priority":100,"source":"project_formula","location":text}
    except (ValueError,KeyError,SyntaxError,ZeroDivisionError,InvalidOperation):
        return None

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
    derived_cache={}
    def resolve_fact(key):
        if key not in derived_cache:derived_cache[key]=formula_fact(facts,key,formulas)
        return derived_cache[key]
    wanted = requested_periods(data)
    target_starts={x["end"]:x.get("start") for x in (data.get("target",{}).get("details") or {}).get("target_reporting_periods",[]) if isinstance(x,dict) and x.get("end")}
    all_source = sorted({k[1] for k in facts}, reverse=True)
    if not wanted:
        cutoff = (data.get("target",{}).get("details") or {}).get("reporting_cutoff")
        wanted = sorted({cutoff, *[p for p in all_source if cutoff and p[:4] < cutoff[:4]]}, reverse=True) if cutoff else all_source
    default_unit = None; positions=[]; table_specs=[]; known_accounts=set(CORE)|PRIMARY_ACCOUNTS|{a for (sc,pe,a),rs in facts.items() if any(x["priority"]==100 for x in rs) and not re.search(r"有限公司|有限责任公司|股份公司",a)}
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
              "periods":active,"starts":target_starts,"unit":u,"scope":t["scope"] or "consolidated", "labels":sorted({f["account"] for f in fs})}
        table_specs.append(spec)
        grouped=defaultdict(list)
        for f in fs:
            grouped[(f["account"],f["unit"],f["scope"],f["row"])].append(f);known_accounts.add(f["account"])
        instances=defaultdict(int)
        for (a,measure,sc,ri), originals in grouped.items():
            occurrence=instances[(a,measure,sc)];instances[(a,measure,sc)]+=1
            for p in active:
                before=next((f for f in originals if f["period"]==p), None)
                representative=before or originals[0]
                expected_start=target_starts.get(p) or p[:4]+"-01-01" if a in FLOW or t["family"] in {"income","cash"} else None
                fact=resolve_fact((representative["scope"],p,a,expected_start,measure))
                if measure=="%" and a not in RATIOS:
                    fact=None  # A monetary literal is never a composition percentage.
                    denom=account(t["rows"][-1][0]["text"])
                    if t["family"] in {"固定资产","无形资产","存货"}:denom=t["family"]
                    numerator=unique_fact(facts,(representative["scope"],p,a))
                    denominator=unique_fact(facts,(representative["scope"],p,denom))
                    fact=({"value":str(Decimal(numerator["value"])/Decimal(denominator["value"])*100),
                           "source":"composition_ratio","priority":100,"location":t["title"]}
                          if numerator and denominator and Decimal(denominator["value"])>0 else None)
                conflict = bool(facts.get((representative["scope"],p,a))) and fact is None
                expected = fact["value"] if fact else before["value"] if before and not conflict else None
                positions.append({"id":f"t:{spec['id']}:{occurrence}:{sc}:{a}:{measure}:{p}","kind":"cell","table":spec["id"],
                    "account":a,"occurrence":occurrence,"label":representative["label"],"scope":representative["scope"],"period":p,"start":expected_start,
                    "unit":measure,"precision":representative["precision"],"expected":expected,
                    "action":"update" if fact else "unresolved" if conflict else "retain" if before else "retain_absence" if representative["value"] is None and all(f["value"] is None for f in originals if f["period"] in active) else "unresolved",
                    "source":fact,"old":before or representative})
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
    labels=sorted({*(a.split("/")[-1] for a in known_accounts if len(a.split("/")[-1])>=3 and re.search(r"[\u4e00-\u9fff]|EBITDA",a.split("/")[-1])),*ALIASES},key=len,reverse=True)
    label_rx=re.compile("|".join(re.escape(a) for a in labels)) if labels else re.compile(r"(?!x)x")
    qualified_accounts=defaultdict(set)
    for key in facts:
        if "/" in key[2]:qualified_accounts[key[2].split("/")[-1]].add(key[2])
    for b in baseline["blocks"]:
        if b["kind"]!="p" or b["external"]:
            continue
        txt=b["text"]; ps=periods(txt); spans=[p["span"] for p in ps]
        occurrences=list(label_rx.finditer(compact(txt)))
        if not occurrences:
            continue
        last_amount=None
        candidates=prose_amounts(txt)
        grouped=defaultdict(list)
        for i,m in enumerate(candidates):
            prior=txt[max(0,m["span"][0]-200):m["span"][0]]
            hits=list(label_rx.finditer(compact(prior)))
            if hits:grouped[account(hits[-1][0])].append(i)
        old_periods=sorted({x["end"] for x in ps})
        declared=sorted({x.get("end") for x in data.get("source_reporting_periods",[]) if x.get("end")})
        baseline_cutoff=max(declared or [p for t in table_specs for p in t["baseline_periods"]],default=None)
        for index,m in enumerate(candidates):
            if any(a<=m["span"][0]<z for a,z in spans):
                continue
            prior=txt[max(0,m["span"][0]-200):m["span"][0]]
            hits=list(label_rx.finditer(compact(prior)))
            if not hits:
                continue
            a=account(hits[-1][0])
            qualified=set(qualified_accounts.get(a,())) if a not in PRIMARY_ACCOUNTS else set()
            category=next((c for c in {"固定资产","无形资产","存货"} if c in prior),None)
            if category:qualified={x for x in qualified if x.startswith(category+"/")}
            if len(qualified)==1:a=next(iter(qualified))
            prior_ps=[p for p in ps if p["span"][1]<=m["span"][0]]
            op=prior_ps[-1]["end"] if prior_ps else None
            raw_account=account(hits[-1][0])
            group=grouped.get(raw_account,[])
            if "分别" in prior and len(group)>1:
                seq=old_periods or declared
                if len(group)==len(seq):
                    offset=group.index(index);op=seq[offset]
                else:
                    op=None
            elif not op and re.search(r"最近一期|最近期末|截至报告期末",txt) and declared:
                op=declared[-1]
            np=wanted[0] if wanted and op and op==baseline_cutoff else op
            if "分别" in prior and len(group)>1 and old_periods and baseline_cutoff in old_periods and (not declared or set(old_periods)==set(declared)) and len(group)==len(old_periods) and len(wanted)==len(old_periods):
                np=sorted(wanted)[group.index(index)]
            other_entity=bool(re.search(r"担保人|担保方|担保公司|增信主体|全国|全省|全市|全行业",prior))
            if other_entity:np=op
            financial_suffix=compact(prior)[hits[-1].end():]
            before_account=compact(prior)[:hits[-1].start()]
            constraint=bool(re.search(r"不(?:得)?超过|不低于|不得低于|高于|低于|超过|达到.*条件",financial_suffix))
            ambiguous=bool(re.search(r"增加|减少|增长|下降|上升|变动额|差额|减幅|增幅|投资额|投资|原值|原价|账面净值|累计折旧|累计摊销|减值准备|不含|扣除|剔除",financial_suffix)
                           or re.search(r"(?:[0-9一二三四五六七八九十]+年(?:以上|以下)|前[0-9一二三四五六七八九十]+大|受限|关联方|其他|长期|短期|经营性|投资性)(?:的)?$|对[^。；;，,]{1,40}(?:的)?$",before_account))
            if constraint:np=op
            sc=b["scope"] or "consolidated";value=m["value"]
            foreign_reference=bool(re.search(r"子公司|参股公司|标的公司|标的资产",prior))
            if foreign_reference:other_entity=True;np=op
            expected_start=(target_starts.get(np) or (np[:4]+"-01-01" if np else None)) if a in FLOW or a.startswith(("cash/","income/")) else None
            fact=resolve_fact((sc,np,a,expected_start,m["unit"])) if np and not other_entity and not constraint and not ambiguous else None
            if other_entity:ambiguous=False
            if not ambiguous and not constraint and m["unit"]=="%" and last_amount and a=="资产总计" and re.search(r"占|比重|比例",prior):
                denominator=unique_fact(facts,(sc,np,a));numerator=unique_fact(facts,(sc,np,last_amount))
                a=last_amount+"/占资产总计比例"
                fact=({"value":str(Decimal(numerator["value"])/Decimal(denominator["value"])*100),
                       "source":"narrative_ratio","location":txt,"priority":100}
                      if numerator and denominator and Decimal(denominator["value"])>0 else None)
            elif m["unit"] in {"元","万元","亿元"}:
                last_amount=a if fact and not ambiguous and not constraint else None
            elif m["unit"]=="%" and a not in RATIOS and (not fact or fact.get("source")!="project_formula"):
                fact=None
            conflict=bool(facts.get((sc,np,a))) and fact is None and not other_entity and not constraint
            positions.append({"id":f"p:{b['block']}:{m['span'][0]}","kind":"prose","block":b["block"],
                "text":txt,"section":b.get("section"),"account":a,"scope":sc,"period":np,"start":expected_start,"old_period":op,"unit":m["unit"],
                "precision":max(0,-value.as_tuple().exponent) if value is not None else 2,
                "expected":fact["value"] if fact else str(value*SCALES[m["unit"]]) if value is not None and np==op and not ambiguous and not conflict and (op is not None or constraint) else None,
                "action":"update" if fact else "retain" if np==op and not ambiguous and not conflict and (op is not None or constraint) else "unresolved",
                "reason":"narrative_delta_or_subset" if ambiguous else "financial_constraint_preserved" if constraint else None,"source":fact,
                "span":m["span"],"old_literal":m["literal"],"unit_suffix":m["unit_suffix"],
                "period_index":group.index(index) if "分别" in prior and len(group)>1 and len(group)==len(old_periods) else None,
                "period_count":len(group) if "分别" in prior and len(group)>1 and len(group)==len(old_periods) else None})
    for auxiliary in baseline.get("auxiliary",[]):
        for amount in prose_amounts(auxiliary["text"]):
            hits=list(label_rx.finditer(compact(auxiliary["text"][:amount["span"][0]])))
            if hits:
                positions.append({"id":f"aux:{auxiliary['part']}:{amount['span'][0]}","kind":"unlocated",
                    "account":account(hits[-1][0]),"scope":scope(auxiliary["text"]),"period":None,
                    "expected":None,"action":"uncovered","reason":"auxiliary_financial_reference_unlocated"})
    return {"version":VERSION,"input_hash":data.get("input_hash"),"baseline_sha256":data.get("baseline_sha256"),
            "positions":positions,"tables":table_specs,"unresolved":unresolved,
            "source_facts":[{"scope":s,"period":p,"account":a,**r} for (s,p,a),rs in facts.items() for r in rs]}

def write_plan(data, layouts, path):
    plan=build_plan(data,layouts)
    Path(path).write_text(json.dumps(plan,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    return plan

def display(value, measure, precision):
    n=(Decimal(value)/SCALES[measure]).quantize(Decimal(1).scaleb(-precision),rounding=ROUND_HALF_UP)
    return f"{n:,.{precision}f}"

def select_tables(plan, blocks):
    tables=[t for t in blocks if t["kind"]=="t"];matched={};cache={}
    for spec in plan.get("tables",[]):
        scored=[];expected=set(spec.get("labels",[]))
        for t in tables:
            if t["family"]!=spec["family"] or (t["scope"] or "consolidated")!=spec["scope"] or t["external"]:continue
            fs=fields(t,default_scope=spec["scope"],default_unit=spec["unit"])
            score=len(expected & {f["account"] for f in fs})/max(1,len(expected))
            scored.append((score,t,fs))
        best=max((n for n,t,fs in scored),default=0)
        chosen=[(t,fs) for n,t,fs in scored if n==best and n>=.9]
        if len(chosen)>1:
            identifier=re.search(r"表\s*\d+\s*[-—]\s*\d+",spec["title"])
            if identifier:
                anchored=[(t,fs) for t,fs in chosen if compact(identifier[0]) in compact(t["title"])]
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
    labels={*ALIASES,*PRIMARY_ACCOUNTS,*(a.split("/")[-1] for a in accounts if "占资产总计比例" not in a)}
    labels={a for a in labels if len(a)>=3 and re.search(r"[\u4e00-\u9fff]|EBITDA",a)}
    rx=re.compile("|".join(re.escape(a) for a in sorted(labels,key=len,reverse=True)))
    result=[];previous=None
    for m in prose_amounts(text):
        prefix=text[max(0,m["span"][0]-200):m["span"][0]]
        hits=list(rx.finditer(compact(prefix)))
        if not hits:continue
        a=account(hits[-1][0]);ps=[d for d in periods(text) if d["span"][1]<=m["span"][0]]
        if m["unit"]=="%" and a=="资产总计" and previous:
            a=previous+"/占资产总计比例"
        elif m["unit"] in {"元","万元","亿元"}:
            previous=a
        result.append({**m,"account":a,"period":ps[-1]["end"] if ps else None})
    return result

def reference_account(key):
    if key.endswith("/占资产总计比例"):
        return key.split("/")[-2]+"/占资产总计比例"
    return key.split("/")[-1]


def audit(plan, blocks, selection=None):
    matched,field_cache=selection or select_tables(plan,blocks)
    paragraphs=[p for p in blocks if p["kind"]=="p"]
    def shape(txt):
        marker=re.match(r"^\s*(\d+)[、.]",txt)
        suffix=txt[marker.end():] if marker else txt
        return (marker[1]+":" if marker else "")+compact(NUM.sub("#",DATE.sub("@",suffix)))
    prose_index=defaultdict(list);anchor_index=defaultdict(list)
    for b in paragraphs:
        prose_index[shape(b["text"])].append(b)
        marker=re.match(r"^\s*(\d+)[、.]",b["text"])
        if marker:anchor_index[(b.get("section"),marker[1])].append(b)
    copies=defaultdict(set)
    for p in plan["positions"]:
        if p["kind"]=="cell":copies[(p["table"],p["account"],p["unit"],p["scope"])].add(p.get("occurrence",0))
    grouped_prose=defaultdict(list)
    for p in plan["positions"]:
        if p["kind"]=="prose":grouped_prose[p["block"]].append(p)
    mapped_labels=defaultdict(set)
    for original in plan["positions"]:
        label=(original.get("source") or {}).get("original_label")
        if original["kind"]=="cell" and label:mapped_labels[(original["table"],original["account"])].add(label)
    items=[]
    for p in plan["positions"]:
        result={**p,"verdict":"uncovered","target":None}
        if p["kind"]=="unlocated":items.append(result);continue
        if p["action"]=="retain_absence" and p["expected"] is None:
            result["verdict"]="unresolved";items.append(result);continue
        absence=p["expected"] is None and p["action"]=="retain"
        if p["expected"] is None and not absence:
            result["verdict"]="unresolved";items.append(result);continue
        if p["kind"]=="cell":
            t=matched.get(p["table"])
            if t:
                fs=field_cache[p["table"]]
                candidates=[f for f in fs if f["account"]==p["account"] and f["scope"]==p["scope"] and f["period"]==p["period"] and f["unit"]==p["unit"] and (not p.get("start") or (f.get("start") or f["period"][:4]+"-01-01")==p["start"])]
                count=len(copies[(p["table"],p["account"],p["unit"],p["scope"])])
                if len(candidates)==count and p.get("occurrence",0)<len(candidates):
                    f=sorted(candidates,key=lambda x:x["row"])[p.get("occurrence",0)]
                    result["target"]={"block":t["block"],"row":f["row"],"cell":f["cell"],"text":f["text"]}
                    if absence:
                        result["verdict"]="correct" if compact(f["text"])==compact((p.get("old") or {}).get("text","")) else "wrong"
                    else:
                        wanted=display(p["expected"],p["unit"],p["precision"])
                        result["verdict"]="correct" if decimal(f["text"])==decimal(wanted) else "missing" if f["value"] is None else "wrong"
                elif not candidates:
                    present=[f for f in fs if f["account"]==p["account"] and f["scope"]==p["scope"] and f["unit"]==p["unit"]]
                    alternatives=mapped_labels[(p["table"],p["account"])]
                    changed_label=any(f["account"] in alternatives and f["scope"]==p["scope"] and f["unit"]==p["unit"] for f in fs)
                    if not present and changed_label:
                        result["reason"]="financial_concept_label_changed"
                    elif not present and not absence:
                        result["verdict"]="missing";result["target"]={"block":t["block"],"insert":True}
        else:
            candidates=[b for b in prose_index.get(shape(p["text"]),[]) if not b["external"] and b.get("section")==p.get("section")]
            fallback=False
            if not candidates:
                marker=re.match(r"^\s*(\d+)[、.]",p["text"])
                group=grouped_prose[p["block"]]
                if marker and all(x["expected"] is not None for x in group):
                    token=p["account"].split("/")[1] if "/" in p["account"] else p["account"]
                    candidates=[b for b in anchor_index.get((p.get("section"),marker[1]),[]) if token in compact(b["text"]) and not b["external"]]
                    fallback=bool(candidates)
            if len(candidates)==1:
                b=candidates[0]
                if fallback:
                    group=grouped_prose[p["block"]]
                    result["target"]={"block":b["block"],"anchor_only":True}
                    refs=narrative_references(b["text"],[x["account"] for x in group])
                    key=reference_account(p["account"])
                    choices=[x for x in refs if x["account"]==key and x["unit"]==p["unit"]]
                    same=[x for x in group if x["account"]==p["account"] and x["unit"]==p["unit"]]
                    if len(choices)==len(same)==1:
                        m=choices[0]
                        result["target"]={"block":b["block"],"span":m["span"],"text":m["literal"]}
                        correct=m["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) and m["period"]==p["period"]
                        result["verdict"]="correct" if correct else "missing" if p["action"]=="update" and m["period"]==p["old_period"] else "wrong"
                else:
                    matches=prose_amounts(b["text"]);originals=prose_amounts(p["text"])
                    index=next((i for i,m in enumerate(originals) if m["span"][0]==p["span"][0]),None)
                    if index is not None and index<len(matches):
                        m=matches[index];ps=periods(b["text"])
                        if p.get("period_count"):
                            observed=sorted({x["end"] for x in ps})
                            period=observed[p["period_index"]] if len(observed)==p["period_count"] else None
                        else:
                            prior=[x for x in ps if x["span"][1]<=m["span"][0]]
                            period=prior[-1]["end"] if prior else None
                        result["target"]={"block":b["block"],"span":m["span"],"text":m["literal"]}
                        correct=m["unit"]==p["unit"] and m["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) and period==p["period"]
                        result["verdict"]="uncovered" if period is None else "correct" if correct else "missing" if p["action"]=="update" and period==p["old_period"] else "wrong"
        items.append(result)
    counts={k:sum(i["verdict"]==k for i in items) for k in ["correct","missing","wrong","uncovered","unresolved"]}
    return {"version":VERSION,"total":len(items),"covered":sum(counts[k] for k in ["correct","missing","wrong"]),
            **counts,"positions":items,"unresolved_sources":plan.get("unresolved",[])}

def roll_table_periods(root, plan, patcher, author, blocks=None, selection=None):
    body=root.find(q("body"));blocks=blocks if blocks is not None else layout_document(body);matched,cache=selection or select_tables(plan,blocks)
    corrections=[]
    for spec in plan.get("tables",[]):
        t=matched.get(spec["id"])
        if t is None:continue
        fs=cache[spec["id"]];old=sorted({f["period"] for f in fs},reverse=True)
        if old==spec["periods"] or len(old)!=len(spec["periods"]):continue
        ps=[p for p in plan["positions"] if p["kind"]=="cell" and p["table"]==spec["id"]]
        if any(p["expected"] is None and p["action"] not in {"retain","retain_absence"} for p in ps):continue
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

def repair_document(root, plan, author):
    patcher=Patcher(root,True,author)
    body=root.find(q("body"));blocks=layout_document(body);selection=select_tables(plan,blocks)
    corrected=roll_table_periods(root,plan,patcher,author,blocks,selection)
    if corrected:
        blocks=layout_document(body);selection=None
    result=audit(plan,blocks,selection)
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
                if not try_replace(target,raw,raw[:offset]+prefix+value+raw[offset:],patcher,author):continue
                corrected.append(last["id"]);continue
            if found:continue
            clause=group[0]["text"][:max(p["span"][1] for p in group)]
            if len(clause)>500 or not periods(clause):continue
            changes=[(*p["span"],display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")) for p in group]
            mapping={p["old_period"]:p["period"] for p in group if p["old_period"]}
            for d in periods(clause):
                if d["end"] in mapping:changes.append((*d["span"],period_text(mapping[d["end"]],bool(d["start"] or "年度" in d["raw"]),next((p.get("start") for p in group if p["old_period"]==d["end"] and p.get("start")),None))))
            for lo,hi,value in sorted(changes,reverse=True):clause=clause[:lo]+value+clause[hi:]
            clause=re.sub(r"^\s*\d+[、.]","",clause).rstrip("，,")+"。"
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
        table=body[target["block"]];cell=table.findall(q("tr"))[target["row"]].findall(q("tc"))[target["cell"]]
        ps=cell.findall(q("p"))
        if len(ps)!=1:continue
        new=display(p["expected"],p["unit"],p["precision"]) if p["expected"] is not None else (p.get("old") or {}).get("text","")
        if try_replace(ps[0],target["text"],new,patcher,author):corrected.append(p["id"])
    from lxml import etree as E
    for (bi,a),items in inserts.items():
        table=body[bi];layout=next(t for t in blocks if t["block"]==bi)
        cols,_=numeric_columns(layout,default_scope=items[0]["scope"],default_unit=items[0]["unit"])
        template=next((r for r in reversed(table.findall(q("tr")))
                       if len(r.findall(q("tc")))==len(cols)+1 and r.find(q("trPr")+"/"+q("del")) is None
                       and not re.search(r"合计|总计",paragraph_text(r.find(q("tc")+"/"+q("p")))) ),None)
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
        for fact in plan.get("source_facts",[]):
            if (fact["scope"]==items[0]["scope"] and fact["period"]==items[0]["period"]
                and fact["source"]==f.get("source") and fact.get("table_context")==f.get("table_context")
                and fact.get("order",-1)>f.get("order",10**9)):
                for rr in table_layout(table):
                    if rr and account(rr[0]["text"])==fact["account"]:next_rows.append((fact["order"],rr[0]["row"]))
        if next_rows:
            _,ri=min(next_rows);table.insert(table.index(table.findall(q("tr"))[ri]),row)
        else:table.append(row)
        corrected.extend(p["id"] for p in items)
    final=audit(plan,layout_document(body)) if corrected else result;final["corrected"]=corrected
    return final

def summary(report):
    return {"version":"direct-financial-v1","status":"mismatch" if report["missing"]+report["wrong"] else
            "not_checked" if not report["total"] or report["uncovered"]+report["unresolved"] or report["unresolved_sources"] else "passed",
            "compared":report["covered"],"coverage":{k:report[k] for k in ["total","covered","correct","missing","wrong","uncovered","unresolved"]},
            "issues":[{"code":"FINANCIAL_"+p["verdict"].upper(),"position_id":p["id"],"metric":p["account"],
                       "scope":p["scope"],"period":p["period"]} for p in report["positions"] if p["verdict"] in {"missing","wrong"}][:100],
            "unchecked":(["financial_occurrences_uncovered"] if report["uncovered"] else [])+\
                (["financial_occurrences_unresolved"] if report["unresolved"] else [])+report.get("unresolved_sources",[])[:98],
            "corrected":len(report.get("corrected",[]))}
