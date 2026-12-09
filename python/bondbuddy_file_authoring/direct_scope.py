"""Trusted coarse scope floor; source binding is not proof of financial accuracy."""
from __future__ import annotations
import difflib
import hashlib
import json
import re
from pathlib import Path

VERSION="direct-update-scope-v1"
POLICY_PATH=Path(__file__).with_name("scope-policy.json")
FIN_ROLES={"audit","financial","interimFinancial","notes","accountDetails"}
FIN_TOPICS={"financial_data","financial_link","financial_analysis"}
FIN_WORDS=re.compile(r"资产|负债|收入|利润|成本|费用|现金|应收|应付|存货|借款|实收资本|资本公积|债务|权益|净额|余额|财务|偿债|增长率|占比|科目")
TOPIC_WORDS={
"registration":r"注册|额度|申报","issue_terms":r"发行|债券|期限|票面|利率|回售",
"agencies":r"承销|机构|受托|会计师|律师","rating":r"评级|展望|AAA|AA|信用等级",
"guarantee":r"担保|保证|增信|责任|质押|抵押","fund_use":r"资金|用途|偿还|补充|项目",
"project":r"项目|建设|投资","prior_fund_use":r"前次|募集资金|使用",
"trustee":r"受托|履约|持有人","issuer_profile":r"名称|公司|注册|住所|成立|资本",
"ownership":r"股权|股东|控制|持股","governance":r"章程|治理|董事会|股东会|架构",
"personnel":r"董事|监事|任期|任职|经理|履历","credit_records":r"征信|信贷|逾期|信用",
"legal_records":r"诉讼|处罚|失信|仲裁","legal_project":r"法律|合同|意见|诉讼|合规",
"debt":r"债务|借款|融资|余额|利率|期限","facilities":r"授信|额度|银行",
"outstanding_bonds":r"债券|存续|发行","guarantor_profile":r"担保人|评级|资质",
"collateral":r"抵押|质押|资产|权属|评估","business":r"业务|经营|产品|销售|生产",
"industry":r"行业|市场|统计|产业"}

class ScopeError(ValueError):
    def __init__(self,code,message):
        super().__init__(message);self.code=code

def policy():
    return json.loads(POLICY_PATH.read_text("utf-8"))

def filled(value):
    if value is None:return False
    if isinstance(value,str):return bool(value.strip())
    if isinstance(value,dict):return any(filled(v) for v in value.values())
    if isinstance(value,list):return any(filled(v) for v in value)
    return True  # zero is a known value

def financial_fact(text):
    # Share the existing account catalog rather than enumerate only common items.
    if FIN_WORDS.search(text) or re.search(r"授信额度|货币资金|担保金额|受限资金|折旧|减值",text):return True
    try:
        try:from .financial_occurrences import PRIMARY_ACCOUNTS,ALIASES
        except ImportError:from financial_occurrences import PRIMARY_ACCOUNTS,ALIASES
        compact=re.sub(r"\s","",text)
        return any(name in compact for name in PRIMARY_ACCOUNTS|set(ALIASES))
    except (ValueError,TypeError):return False

def readable(value):
    if isinstance(value,str):return value.strip()
    if isinstance(value,dict):return " ".join(readable(v) for v in value.values() if filled(v))
    if isinstance(value,list):return " ".join(readable(v) for v in value if filled(v))
    return str(value)

def field_value(data,path):
    if not isinstance(path,str) or not path.startswith("target.details."):
        raise ScopeError("SCOPE_FIELD","必须引用真实的 target.details 字段。")
    keys=path.split(".")[2:];value=data.get("target",{}).get("details",{})
    if keys and keys[0]=="funding_uses" and (len(keys)<3 or not keys[1].isdigit()):
        raise ScopeError("SCOPE_FIELD","资金用途须引用具体条目的已填成员。")
    if keys and keys[0] in {"issuance_amount","registration_amount"} and len(keys)!=1:
        raise ScopeError("SCOPE_FIELD","金额须绑定完整金额与单位字段。")
    if not keys or keys[0] not in policy()["form_fields"]:
        raise ScopeError("SCOPE_FIELD","该表单字段不提供修改权限。")
    try:
        for key in keys:value=value[int(key)] if isinstance(value,list) else value[key]
    except (KeyError,ValueError,IndexError,TypeError):value=None
    if not filled(value):raise ScopeError("SCOPE_EMPTY_FIELD","未填写的字段不放开修改。")
    if keys[-1]=="purpose" and isinstance(value,str):
        value=data.get("scope_form_labels",{}).get("funding_purposes",{}).get(value,value)
    return keys[0],value

def node_text(node):
    try:from .word_patch import q,paragraph_text
    except ImportError:from word_patch import q,paragraph_text
    return "\n".join(paragraph_text(p) for p in node.iter(q("p")))

def table_row_context(table,row):
    """Keep the leading header hierarchy, stopping before numeric data rows."""
    try:from .word_patch import q
    except ImportError:from word_patch import q
    headers=[]
    for i,candidate in enumerate(table.findall(q("tr"))[:4]):
        cells=candidate.findall(q("tc"))
        if i and any(re.fullmatch(r"[-+−－]?[0-9０-９,.，．%％]+",node_text(cell).strip()) for cell in cells[1:]):break
        headers.append(node_text(candidate))
    return node_text(row)+" "+" ".join(headers)

def financial_period_label(text):
    # A bare numeric cell is never a period heading. Quarter/half-year labels
    # may change their spelling when a new interim period replaces the old one.
    from unicodedata import normalize
    text=re.sub(r"\s+","",normalize("NFKC",text))
    return bool(re.search(r"20[0-9]{2}(?:年|[-/][0-9]{1,2})",text) and
                re.fullmatch(r"[0-9０-９年月日季末度至—\-/、，及和一二三四上下半\s]+",text))
def section_of(text):
    aliases=sorted([(a,c) for c,names in policy()["sections"].items() for a in names],key=lambda x:len(x[0]),reverse=True)
    return next((c for a,c in aliases if a in text),None)

def sections_for_body(body):
    try:from .word_patch import q,paragraph_text
    except ImportError:from word_patch import q,paragraph_text
    current=None;result={}
    for i,node in enumerate(body):
        if node.tag==q("p"):
            text=paragraph_text(node).strip();style=node.find(q("pPr")+"/"+q("pStyle"))
            name=style.get(q("val"),"") if style is not None else ""
            heading=re.match(r"(?:第.{1,10}[章节节]|[一二三四五六七八九十]+[、.．]|[0-9]+[.．、])",text)
            if text and (re.search(r"heading|标题",name,re.I) or len(text)<=45 and (heading or text in sum(policy()["sections"].values(),[]))):
                current=section_of(text) or current
        result[i]=current
    return result

def retained_analysis(old,new,data,reason,texts):
    periods=data.get("target",{}).get("details",{}).get("target_reporting_periods",[])
    years={str(p.get("year","")) for p in periods}|{str(p.get("end",""))[:4] for p in periods}
    for sentence in re.split(r"(?<=[。；;])",old):
        pair=re.search(r"(20\d{2})年?.{0,20}(?:较|比).{0,8}(20\d{2})",sentence)
        cause=re.search(r"(主要系|主要因为|主要由于|原因|由于).*",sentence)
        if not pair or not cause or years and not {pair[1],pair[2]}<=years:continue
        if sentence.strip() in new:continue
        # A model's reason label alone cannot release a protected old analysis.
        correction=reason=="correction" and any(re.search(r"更正|追溯|重述|调整",t) for t in texts)
        explicit=reason=="explicit_requirement" and any(re.search(r"重写|改写|修改",t) and pair[1] in t and pair[2] in t for t in texts)
        if not correction and not explicit and (reason!="restatement" or cause[0] not in new):
            raise ScopeError("SCOPE_HISTORICAL_ANALYSIS","仍适用的历史比较分析必须逐字保留。")

def inferred_content_role(text):
    patterns={"guarantee":r"担保合同|保证合同|增信协议","governance":r"公司章程|公司治理制度",
              "resolutions":r"董事会决议|股东会决议|股东大会决议","rating":r"信用评级报告|跟踪评级报告",
              "credit":r"企业信用报告|征信报告","industry":r"行业研究报告|行业统计报告",
              "audit":r"审计报告","financial":r"财务报表"}
    roles={role for role,pattern in patterns.items() if re.search(pattern,text[:1500])}
    if "audit" in roles:roles.discard("financial")
    return next(iter(roles)) if len(roles)==1 else None

def material_text(data,source,records,root):
    matches=[m for m in data.get("materials",[]) if m.get("material_id")==source.get("material_id")]
    if len(matches)!=1:raise ScopeError("SCOPE_SOURCE","材料引用不存在或不唯一。")
    m=matches[0]
    if m.get("editing_baseline") or m.get("role") in {"historical","reference","project_output","review_report"}:
        raise ScopeError("SCOPE_REFERENCE","原稿、参考稿和内部报告不提供新事实修改权限。")
    quote,loc=source.get("quote"),source.get("location")
    if not isinstance(quote,str) or not quote.strip() or not isinstance(loc,str):
        raise ScopeError("SCOPE_EVIDENCE","必须有材料定位及原文引文。")
    if records is not None:
        text=records["by_location"].get((m.get("path"),loc),"") if isinstance(records,dict) else "\n".join(r.get("text","") for r in records if r.get("file")==m.get("path") and r.get("location")==loc)
    else:
        try:from .read_material import MaterialReader
        except ImportError:from read_material import MaterialReader
        path=(root/m["path"]).resolve()
        if not path.is_relative_to(root.resolve()) or path.is_symlink() or not path.is_file():
            raise ScopeError("SCOPE_SOURCE","材料路径不可读取。")
        if m.get("sha256") and hashlib.sha256(path.read_bytes()).hexdigest()!=m["sha256"]:
            raise ScopeError("SCOPE_SOURCE","材料字节与锁定输入不同。")
        with MaterialReader(physical_docx_cells=True) as reader:text=reader.read(path,loc).get("text","")
    if quote not in text:raise ScopeError("SCOPE_EVIDENCE","引文不在对应原件位置。")
    if m.get("role")=="other" and source.get("content_role"):
        if records is not None:
            corpus=records["by_file"].get(m.get("path"),"") if isinstance(records,dict) else "".join(r.get("text","") for r in records if r.get("file")==m.get("path"))
        else:
            if path.suffix.lower() not in {".docx",".txt",".md"}:
                raise ScopeError("SCOPE_SUBTYPE","此格式尚不能独立确认其他材料子类型，需人工确认。")
            if path.suffix.lower()==".docx":
                from zipfile import ZipFile
                try:from .word_patch import xml
                except ImportError:from word_patch import xml
                with ZipFile(path) as archive:corpus=node_text(xml(archive.read("word/document.xml")))
            else:corpus=path.read_text("utf-8-sig")
        actual=inferred_content_role(corpus)
        if actual!=source["content_role"]:
            raise ScopeError("SCOPE_SUBTYPE","其他材料的实际内容不能确认所报子类型。")
        m={**m,"scope_content_role":actual}
    issuer=data.get("target",{}).get("issuer_name")
    if records is not None and issuer and m.get("scope_content_role",m.get("role")) not in {"industry","guarantorMaterials"}:
        corpus=records["by_file"].get(m.get("path"),"") if isinstance(records,dict) else "".join(r.get("text","") for r in records if r.get("file")==m.get("path"))
        normalize=lambda t:re.sub(r"\s","",t)
        if normalize(issuer) not in normalize(corpus):
            raise ScopeError("SCOPE_SUBJECT","材料中无法对应目标发行人，需人工确认。")
    return m,quote

def amount_displays(text):
    from decimal import Decimal
    results=[]
    factors={"元":1,"万元":10000,"亿元":100000000}
    for raw,unit in re.findall(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(亿元|万元|元)",text):
        value=Decimal(raw.replace(",",""))*factors[unit]
        for label,factor in factors.items():
            rendered=format(value/factor,"f")
            if "." in rendered:rendered=rendered.rstrip("0").rstrip(".")
            results.append(rendered+label)
    return results

def validate_fact_diff(old,new,facts,texts):
    if not isinstance(facts,list) or not facts:
        raise ScopeError("SCOPE_FACT_DIFF","非财务修改必须逐项绑定原文事实和材料/表单中的新事实。")
    before,after=old,new
    normalize=lambda t:re.sub(r"[\s，,。；;：:（）()]","",t)
    for i,fact in enumerate(facts):
        if not isinstance(fact,dict) or not isinstance(fact.get("before"),str) or not isinstance(fact.get("after"),str):
            raise ScopeError("SCOPE_FACT_DIFF","事实差异格式无效。")
        a,b=fact["before"],fact["after"]
        if normalize(a)==normalize(b):raise ScopeError("SCOPE_FACT_UNCHANGED","事实相同不产生修改。")
        if a and before.count(a)!=1 or b and after.count(b)!=1:
            raise ScopeError("SCOPE_FACT_DIFF","事实片段不在原文/新文中或不唯一。")
        if b and not any(b in text for text in texts):
            raise ScopeError("SCOPE_FACT_VALUE","新事实不在对应原件引文或已填表单中。")
        if not b and not any(re.search(r"取消|终止|不再|撤销|解除",text) for text in texts):
            raise ScopeError("SCOPE_FACT_VALUE","删除事实须有对应依据。")
        marker="FACT"+str(i)
        if a:before=before.replace(a,marker,1)
        if b:after=after.replace(b,marker if a else "",1)
        elif a:before=before.replace(marker,"",1)
    if normalize(before)!=normalize(after):
        raise ScopeError("SCOPE_EXTRA_REWRITE","事实差异以外的文字不得连带改写。")

def validate_operation(data,op,section,context,records=None,root=None,financial_table=False):
    p=policy();topic,sources=op.get("topic"),op.get("sources")
    if topic not in p["topics"] or not isinstance(sources,list) or not sources:
        raise ScopeError("SCOPE_BINDING","每处修改须有固定主题及来源绑定。")
    old,new=op.get("old",""),op.get("new","")
    if not isinstance(old,str) or not isinstance(new,str):raise ScopeError("SCOPE_BINDING","修改文字无效。")
    texts=[]
    for s in sources:
        if not isinstance(s,dict):raise ScopeError("SCOPE_SOURCE","来源格式无效。")
        kind=s.get("kind")
        if kind=="material":
            m,text=material_text(data,s,records,root);role=m.get("scope_content_role",m.get("role"))
            rule=next((r for r in p["rules"] if r["role"]==role),None)
            allowed=rule and topic in rule["topic_codes"]
            if role in {"other","corporate","issuerStatement","legal","guarantorMaterials"}:
                allowed=allowed and re.search(TOPIC_WORDS.get(topic,FIN_WORDS.pattern),text)
            if role=="guarantorMaterials" and topic in FIN_TOPICS and section not in {"guarantee","credit"}:
                raise ScopeError("SCOPE_SUBJECT","担保人资料不能修改发行人财务事实。")
            if not allowed or topic not in FIN_TOPICS and role in FIN_ROLES:
                raise ScopeError("SCOPE_ROLE","材料类型或内容不支持该修改主题。")
            texts.append(text);texts.extend(amount_displays(text))
        elif kind=="field":
            key,value=field_value(data,s.get("path"));text=readable(value)
            if topic not in p["form_fields"][key] and not (key in {"other_information","supplementary_notes"} and re.search(TOPIC_WORDS.get(topic,r"(?!)"),text)):
                raise ScopeError("SCOPE_FIELD","已填字段只允许修改对应主题。")
            quote=s.get("quote")
            if not isinstance(quote,str) or not quote.strip() or quote not in text:
                raise ScopeError("SCOPE_EVIDENCE","表单引文不属于已填字段。")
            if key=="rating_enhancement" and topic=="guarantee" and not re.search(TOPIC_WORDS["guarantee"],text):
                raise ScopeError("SCOPE_FIELD","评级值不放开担保合同事实。")
            # Check whole newly introduced numbers, rather than a diff digit.
            from decimal import Decimal
            numbers=lambda t:{Decimal(n.replace(",","")) for n in re.findall(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?",t)}
            allowed_numbers=numbers(text)
            if isinstance(value,dict) and "value" in value and "unit" in value:
                units=data.get("scope_form_labels",{}).get("money_units",{})
                factor=units.get(value["unit"],{}).get("multiplier")
                if factor is not None:
                    base=Decimal(str(value["value"]))*Decimal(str(factor))
                    allowed_numbers|={base,base/10000,base/100000000}
                    for u in units.values():
                        rendered=format(base/Decimal(str(u["multiplier"])),"f")
                        if "." in rendered:rendered=rendered.rstrip("0").rstrip(".")
                        texts.append(rendered+u["label"])
            if not numbers(new)-numbers(old)<=allowed_numbers:
                raise ScopeError("SCOPE_FIELD_VALUE","新数值不属于该表单字段，不能用已填字段放开其他事实。")
            for status in ("已批准","已签署","已生效","已获批"):
                if status in new and status not in old and status not in text:
                    raise ScopeError("SCOPE_FIELD_VALUE","表单未填写的批准、签署等状态不能新增。")
            texts.append(text)
        elif kind=="requirement":
            index=s.get("index");rs=data.get("requirements",[])
            if type(index) is not int or not 0<=index<len(rs):
                raise ScopeError("SCOPE_REQUIREMENT","用户要求引用无效。")
            text,quote=rs[index],s.get("quote")
            if not isinstance(quote,str) or not quote.strip() or quote not in text or not re.search(TOPIC_WORDS.get(topic,FIN_WORDS.pattern),quote) or not re.search(r"更新|改为|修改|补充|重写|改写|删除",quote) or re.search(r"(不要|不得|禁止|无需).{0,4}(更新|改为|修改|补充|重写|改写|删除)",quote):
                raise ScopeError("SCOPE_REQUIREMENT","不能自报用户要求修改无关主题。")
            texts.append(quote)
        else:raise ScopeError("SCOPE_REFERENCE","知识和规则不是对应材料。")
    if topic not in FIN_TOPICS:
        explicit=op.get("reason")=="explicit_requirement" and any(s.get("kind")=="requirement" for s in sources)
        if not explicit:validate_fact_diff(old,new,op.get("facts"),texts)
        if section not in p["topics"][topic]["sections"]:
            raise ScopeError("SCOPE_CHAPTER","非财务修改越出对应章节，需人工确认。")
        if not re.search(TOPIC_WORDS.get(topic,r"(?!)"),old+" "+context if old else new+" "+context):
            raise ScopeError("SCOPE_TOPIC","实际改动不属于所报主题。")
    else:
        for clause in re.split(r"[，,。；;]",old):
            if re.search(r"注册资本|担保方式|担保期限|保证期间|法定代表|成立日期|本期发行金额|票面利率",clause) and clause.strip() and clause.strip() not in new:
                raise ScopeError("SCOPE_NONFINANCIAL_FACT","不能把合同、工商等非财务字段报成财务数据。")
        period_only=financial_period_label(old) and financial_period_label(new)
        if not (period_only and financial_table) and ((bool(old) and not financial_fact(old+" "+context)) or (not old and not financial_fact(new+" "+context))):
            raise ScopeError("SCOPE_FINANCIAL_FACT","财务修改须绑定实际财务事实。")
        retained_analysis(old,new,data,op.get("reason"),texts)
        if topic=="financial_data" and not (period_only and financial_table):
            mask=lambda t:re.sub(r"[0-9０-９.,，%％+\-—/年月日季末至万亿圆元人民币()\s]","",t)
            if mask(old)!=mask(new):raise ScopeError("SCOPE_FINANCIAL_TEXT","非数字改动须用必要联动/分析主题。")
        if topic=="financial_link" and not (period_only and financial_table):
            mask=lambda t:re.sub(r"增长|下降|增加|减少|上升|降低|持续|逐年|稳步|波动|保持|总体|呈|趋势|有所|回升|回落|稳定|扩大|收窄|亏损|盈利|转为|同比|较上年|[0-9０-９.,，%％+\-—/年月日季末至万亿圆元人民币()\s]", "", t)
            if mask(old)!=mask(new):raise ScopeError("SCOPE_LINKED_PROSE","联动主题只允许必要数字、期间、方向和趋势变化。")
        if topic=="financial_analysis" and old and old not in new:
            correction=op.get("reason")=="correction" and any(re.search(r"更正|追溯|重述|调整",t) and re.search(r"原因|主要系|由于",t) for t in texts)
            if not correction:raise ScopeError("SCOPE_NEW_ANALYSIS","新增报告期分析不能替代既有原文。")
            validate_fact_diff(old,new,op.get("facts"),texts)
        extra=new.replace(old,"",1) if old else new
        if topic=="financial_analysis" and re.search(r"主要系|主要因为|主要由于|由于",extra) and not any(re.search(r"主要系|主要因为|主要由于|由于|原因",t) for t in texts):
            raise ScopeError("SCOPE_CAUSE","新期变动原因须有材料依据。")
    if not op.get("reason"):raise ScopeError("SCOPE_REASON","须记录实际修改原因。")
    return True

def paragraph_formats(p):
    from .word_patch import q
    from lxml import etree as ET
    groups=[]
    prop=p.find(q("pPr"))
    paragraph=ET.tostring(prop,method="c14n",exclusive=True) if prop is not None else b""
    for run in p.iter(q("r")):
        text="".join((n.text or "") if n.tag==q("t") else "\t" if n.tag==q("tab") else "\n"
                     for n in run.iter() if n.tag in {q("t"),q("tab"),q("br"),q("cr")})
        fmt=run.find(q("rPr"));key=ET.tostring(fmt,method="c14n",exclusive=True) if fmt is not None else b""
        if text:
            if groups and groups[-1][1]==key:groups[-1]=(groups[-1][0]+text,key)
            else:groups.append((text,key))
    return paragraph,groups

def style_slice(groups,start,end):
    result=[];cursor=0
    for text,key in groups:
        lo,hi=max(start-cursor,0),min(end-cursor,len(text))
        if lo<hi:
            part=text[lo:hi]
            if result and result[-1][1]==key:result[-1]=(result[-1][0]+part,key)
            else:result.append((part,key))
        cursor+=len(text)
    return result

def unchanged_format(old,new):
    if old["paragraph_format"]!=new["paragraph_format"]:return False
    m=difflib.SequenceMatcher(None,old["text"],new["text"],autojunk=False)
    return all(style_slice(old["run_formats"],a,b)==style_slice(new["run_formats"],c,d)
               for kind,a,b,c,d in m.get_opcodes() if kind=="equal")

def document_records(parts):
    from .check import parse_xml,resolve_revisions,STORY
    from .word_patch import q,paragraph_text
    result={}
    for name,raw in parts.items():
        if not STORY.fullmatch(name):continue
        root=parse_xml(raw);resolve_revisions(root,True)
        body=root.find(q("body")) if name=="word/document.xml" else root
        if body is None:continue
        sections=sections_for_body(body);rows=[]
        for i,node in enumerate(body):
            node_context=node_text(node)
            financial_table=node.tag==q("tbl") and financial_fact(node_context)
            row_contexts={}
            for para in node.iter(q("p")) if node.tag!=q("p") else [node]:
                pf,rf=paragraph_formats(para)
                context=node_context
                cell=next((n for n in para.iterancestors() if n.tag==q("tc")),None)
                if cell is not None:
                    row=cell.getparent();table=row.getparent()
                    if row not in row_contexts:row_contexts[row]=table_row_context(table,row)
                    context=row_contexts[row]
                location=f"docx/p/{i}"
                if cell is not None:
                    location=f"docx/t/{i}/{list(table.findall(q('tr'))).index(row)}/{list(row.findall(q('tc'))).index(cell)}"
                rows.append({"text":paragraph_text(para),"section":sections.get(i),"context":context,"block":i,"location":location,"paragraph_format":pf,"run_formats":rf,"financial_table":financial_table})
        result[name]=rows
    return result

def audit_document(data,baseline,tracked,ledger,records,financial_plan=None):
    before,after=document_records(baseline),document_records(tracked)
    if not isinstance(records,dict):
        by_location={};by_file={}
        for r in records:
            key=(r.get("file"),r.get("location"))
            by_location[key]=by_location.get(key,"")+"\n"+r.get("text","")
            by_file[r.get("file")]=by_file.get(r.get("file"),"")+"\n"+r.get("text","")
        records={"by_location":by_location,"by_file":by_file}
    ops=ledger.get("operations",[]) if isinstance(ledger,dict) else []
    problems=[];used=set();changed=0
    if not isinstance(ops,list) or any(not isinstance(op,dict) for op in ops):
        problems.append({"code":"SCOPE_LEDGER_INVALID","message":"范围清单的operations必须是有效对象数组。"})
        ops=[op for op in ops if isinstance(op,dict)] if isinstance(ops,list) else []
    automatic={};automatic_labels={}
    if financial_plan:
        from .financial_occurrences import audit,layout_document,q,periods
        from .check import parse_xml,resolve_revisions
        r=parse_xml(tracked["word/document.xml"]);resolve_revisions(r,True)
        report=audit(financial_plan,layout_document(r.find(q("body"))))
        for position in report.get("positions",[]):
            target=position.get("target")
            if position.get("verdict")!="correct" or not target or target.get("anchor_only"):continue
            if position.get("kind")=="cell":
                key=f"docx/t/{target['block']}/{target.get('row')}/{target.get('cell')}"
                automatic.setdefault(key,[]).append((0,len(target.get("text",""))))
                if position.get("action")=="insert":
                    label_key=f"docx/t/{target['block']}/{target.get('row')}/0"
                    automatic_labels.setdefault(label_key,set()).add(position.get("account",""))
                    original=(position.get("source") or {}).get("original_label")
                    if original:automatic_labels[label_key].add(original)
            elif target.get("span"):
                key=f"docx/p/{target['block']}"
                automatic.setdefault(key,[]).append(tuple(target["span"]))
                row=next((x for x in after.get("word/document.xml",[]) if x["location"]==key),None)
                if row:
                    dates=[dt for dt in periods(row["text"]) if dt["end"]==position.get("period") and dt["span"][1]<=target["span"][0]]
                    if dates:automatic[key].append(tuple(dates[-1]["span"]))
    def verified_host_delta(old,new,row):
        spans=automatic.get(row["location"],[])
        if numeric_mask(old)!=numeric_mask(new) or not spans:return False
        return all(any(lo<=c<=d<=hi for lo,hi in spans) for kind,a,b,c,d in difflib.SequenceMatcher(None,old,new,autojunk=False).get_opcodes() if kind!="equal")
    numeric_mask=lambda t:re.sub(r"[0-9０-９.,，%％+\-—/年月日季末至万亿圆元人民币()\s]","",t)
    if not isinstance(ledger,dict) or ledger.get("version")!="direct-batch-v2":
        problems.append({"code":"SCOPE_LEDGER_MISSING","message":"缺少范围绑定清单。"})
    for story in sorted(set(before)|set(after)):
        oldrows,newrows=before.get(story,[]),after.get(story,[])
        same_layout=len(oldrows)==len(newrows) and all(a["location"]==b["location"] for a,b in zip(oldrows,newrows))
        if same_layout:
            # A table of repeated numbers must not be re-paired by text similarity.
            changes=[("equal" if a["text"]==b["text"] else "replace",i,i+1,i,i+1) for i,(a,b) in enumerate(zip(oldrows,newrows))]
        else:
            changes=difflib.SequenceMatcher(None,[r["text"] for r in oldrows],[r["text"] for r in newrows],autojunk=False).get_opcodes()
        for kind,a,b,c,d in changes:
            if kind=="equal":
                for oldrow,newrow in zip(oldrows[a:b],newrows[c:d]):
                    if not unchanged_format(oldrow,newrow):problems.append({"code":"SCOPE_FORMAT","story":story,"block":newrow["block"],"message":"未修改文字的版式或格式被改动。"})
                continue
            for n in range(max(b-a,d-c)):
                old=oldrows[a+n]["text"] if a+n<b else ""
                row=newrows[c+n] if c+n<d else oldrows[a+n]
                new=newrows[c+n]["text"] if c+n<d else ""
                if old==new:continue
                changed+=1
                if a+n<b and c+n<d and not unchanged_format(oldrows[a+n],newrows[c+n]):
                    problems.append({"code":"SCOPE_FORMAT","story":story,"block":row["block"],"message":"文字修改范围外的原格式被改动。"})
                candidate=next((i for i,op in enumerate(ops) if i not in used and op.get("old")==old and op.get("new")==new),None)
                if candidate is None and (verified_host_delta(old,new,row) or not old and new in automatic_labels.get(row["location"],set())):continue
                if candidate is None:
                    candidate=next((i for i,op in enumerate(ops) if i not in used and op.get("old")==old and verified_host_delta(op.get("new",""),new,row)),None)
                if candidate is None:
                    problems.append({"code":"SCOPE_UNBOUND_CHANGE","story":story,"block":row["block"],"message":"实际交付文字改动未绑定来源。"});continue
                used.add(candidate)
                try:
                    if a+n<b and story=="word/document.xml" and ops[candidate].get("location")!=oldrows[a+n]["location"]:
                        raise ScopeError("SCOPE_LOCATION","清单位置与实际原文修改位置不一致。")
                    section=oldrows[a+n]["section"] if a+n<b else row["section"]
                    validate_operation(data,ops[candidate],section,row["context"],records=records,financial_table=row.get("financial_table",False))
                except ScopeError as exc:problems.append({"code":exc.code,"story":story,"block":row["block"],"message":str(exc)})
    return {"version":VERSION,"status":"passed" if not problems else "needs_confirmation","changed":changed,
            "problems":problems,"pending":missing_issue_fields(data)+[e.get("hint","局部修改被拦截") for e in (ledger.get("rejected",[]) if isinstance(ledger,dict) else []) if isinstance(e,dict)],"unused_operations":len(ops)-len(used)}

def missing_issue_fields(data):
    roles={m.get("role") for m in data.get("materials",[]) if not m.get("editing_baseline")}
    details=data.get("target",{}).get("details",{})
    checks=[("发行条款",["issuance_amount","bond_terms"],{"issuancePlan","resolutions"}),
            ("发行机构",["underwriting","other_agencies"],{"issuancePlan","legal"}),
            ("批准或注册",["registration_amount"],{"issuancePlan","resolutions","legal"}),
            ("评级与增信",["rating_enhancement"],{"rating","guarantee","guarantorMaterials"})]
    missing=[label for label,fields,mats in checks if not roles&mats and not any(filled(details.get(k)) for k in fields)]
    return ["本期"+"、".join(missing)+"未提供对应材料或表单信息，保留原文、原值和原时点，需人工确认。"] if missing else []

def read_records(path):
    return [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]
