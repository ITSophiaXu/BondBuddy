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
import unicodedata
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zipfile import ZipFile

try:
    from ..word_patch import q, xml, paragraph_text, serialized, Patcher
except ImportError:
    from word_patch import q, xml, paragraph_text, serialized, Patcher

VERSION = "financial-occurrences-v2"
SCALES = {"元": Decimal(1), "万元": Decimal(10000), "亿元": Decimal(100000000), "%": Decimal(1), "倍": Decimal(1), "元/股": Decimal(1)}
NUM = re.compile(r"[-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?")
DATE = re.compile(r"(?<!\d)(\d{4})年(?:(?:(\d{1,2})\s*[-—–至]\s*)?(\d{1,2})月(?:(\d{1,2})日|末+)?|度+|末+|(?P<half>上半年|下半年|半年度)|第(?P<quarter>[一二三四1-4])季度|(?=[、，,和及]))")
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
    raw=str(text);normalized=[];offsets=[]
    for i,char in enumerate(raw):
        value=unicodedata.normalize('NFKC',char)
        normalized.extend(value);offsets.extend([i]*len(value))
    normalized=''.join(normalized);result=[]
    for m in DATE.finditer(normalized):
        year=int(m[1])
        if not year:continue
        first=int(m[2]) if m[2] else None
        month = int(m[3] or 12)
        if m['half']:
            first=7 if m['half']=='下半年' else 1;month=12 if first==7 else 6
        if m['quarter']:
            quarter='一二三四'.index(m['quarter'])+1 if m['quarter'] in '一二三四' else int(m['quarter'])
            first=(quarter-1)*3+1;month=quarter*3
        if not 1 <= month <= 12:
            continue
        if first is not None and not 1<=first<=month:continue
        day = int(m[4] or calendar.monthrange(year, month)[1])
        if not 1 <= day <= calendar.monthrange(year, month)[1]:
            continue
        end = f"{year:04d}-{month:02d}-{day:02d}"
        lo,hi=offsets[m.start()],offsets[m.end()-1]+1
        result.append({"end": end, "start": f"{year:04d}-{first:02d}-01" if first else None,
                       "raw": raw[lo:hi], "span": [lo,hi]})
    for m in re.finditer(r'(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)',normalized):
        year,month,day=map(int,m.groups())
        if not year or not 1<=month<=12 or not 1<=day<=calendar.monthrange(year,month)[1]:continue
        lo,hi=offsets[m.start()],offsets[m.end()-1]+1
        result.append({'end':f'{year:04d}-{month:02d}-{day:02d}','start':None,'raw':raw[lo:hi],'span':[lo,hi]})
    result.sort(key=lambda item:item['span'])
    merged=[]
    for item in result:
        if merged and re.fullmatch(r'\s*(?:至|到|[-—–~～])\s*',raw[merged[-1]['span'][1]:item['span'][0]]):
            prior=merged[-1]
            if not prior.get('start') and prior['end']<=item['end']:
                merged[-1]={**item,'start':prior['end'],'span':[prior['span'][0],item['span'][1]],
                            'raw':raw[prior['span'][0]:item['span'][1]]}
                continue
        merged.append(item)
    return merged


def entity_literal(text):
    """Normalize presentation glyphs without conflating legal word boundaries."""
    return unicodedata.normalize('NFKC',str(text or '')).strip()


def within_declared_name(text,span,names):
    return any(lo<=span[0] and span[1]<=hi for lo,hi in literal_spans(str(text),tuple(names)))


@lru_cache(maxsize=4096)
def literal_spans(text,names):
    # Compatibility decomposition plus stable canonical ordering gives a
    # linear provenance map even for composed accents, Jamo and wide glyphs.
    chars=[];mapping=[];marks=[]
    def flush():
        for char,index in sorted(marks,key=lambda item:unicodedata.combining(item[0])):
            chars.append(char);mapping.append(index)
        marks.clear()
    for index,char in enumerate(text):
        for part in unicodedata.normalize('NFKD',char):
            if unicodedata.combining(part):marks.append((part,index))
            else:flush();chars.append(part);mapping.append(index)
    flush();normalized=''.join(chars);result=set()
    for name in names:
        if not isinstance(name,str) or not name or name=='unknown':continue
        name=entity_literal(name);needle=unicodedata.normalize('NFKD',name);at=normalized.find(needle)
        while at>=0:
            indexes=mapping[at:at+len(needle)]
            if indexes:
                lo,hi=min(indexes),max(indexes)+1
                if entity_literal(text[lo:hi])==name:result.add((lo,hi))
            at=normalized.find(needle,at+1)
    return tuple(sorted(result))


def semantic_text(text,names):
    """Keep entity identifiers opaque to financial keyword/period grammars."""
    raw=str(text);parts=list(raw)
    for lo,hi in literal_spans(raw,tuple(names)):parts[lo:hi]=['\ue000']*(hi-lo)
    return ''.join(parts)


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
    return "analysis:" + re.sub(r"\ue000+|表\d+(?:[—-]\d+)+[:：]?|最近[一二三四两\d]+年及一期|相关报告期|发行人|单位.*", "", c)[-80:]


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
    if not table.get("_whole_account_complete"):
        return None  # Mere caption similarity never proves an exhaustive net composition.
    title=compact(table.get("title", ""))
    if "账龄" in title and "应付账款" not in title:return None
    if re.search(r"前[五十大0-9]|受限|账面余额|账面原值|账面净值|原价|折旧|减值|有息|期限|占比",title):return None
    names=list({ALIASES.get(a,a) for a in PRIMARY_ACCOUNTS|set(ALIASES) if a in title and ALIASES.get(a,a) in PRIMARY_ACCOUNTS and ALIASES.get(a,a) not in RATIOS})
    names=[a for a in names if not any(a!=b and a in b for b in names)]
    return names[0] if len(names)==1 else None


def segment_name(text):
    return re.sub(r"(?:板块|业务)$", "", re.sub(r"小计$", "", account(text)))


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
    if flow and start and (start[-2:]!='01' or d!=calendar.monthrange(y,m)[1]):
        return period_text(start)+'至'+period_text(end)
    if d!=calendar.monthrange(y,m)[1]:
        return f"{y}年{m}月{d}日"
    first=int(start[5:7]) if start else 1
    return f"{y}年度" if flow and m==12 and first==1 else f"{y}年{first}—{m}月" if flow else f"{y}年末" if m==12 else f"{y}年{m}月末"


def display(value, measure, precision):
    n=(Decimal(value)/SCALES[measure]).quantize(Decimal(1).scaleb(-precision),rounding=ROUND_HALF_UP)
    return f"{n:,.{precision}f}"



REPORT_RELATIVE=re.compile(r"最近[一二三四两0-9]+年(?:及一期)?|近[一二三四两0-9]+年(?:及一期)?|报告期内")

REPORT_SERIES=re.compile(r"(?:\d{4}年(?:度|末|(?:\d{1,2}[-—–]\d{1,2}|\d{1,2})月末?)(?:[、，,及和]\s*)?){2,}")
