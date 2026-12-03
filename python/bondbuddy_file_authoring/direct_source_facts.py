"""Physical, period-bound financial evidence from the immutable materials of one job."""
from __future__ import annotations

import calendar
import hashlib
import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from .word_patch import paragraph_text, q, xml


FINANCIAL_ROLES = {'audit', 'financial', 'interimFinancial', 'notes', 'accountDetails', 'debt', 'outstandingBonds'}
UNIT_SCALE = {'元': 1, '千元': 1000, '万元': 10000, '亿元': 100000000}
UNIT = re.compile(r'(?:金额单位|单位)(?:为|是|[:：])?\s*(?:人民币\s*)?(亿元|万元|千元|元)')
DATE = re.compile(r'(?P<y>(?:19|20)\d{2})(?:年(?:(?:度|末|底)|(?:1\s*[-至—–~～]\s*)?(?P<m>\d{1,2})月(?:(?P<d>\d{1,2})日|末)?)|[-/.](?P<iso_m>\d{1,2})[-/.](?P<iso_d>\d{1,2}))')
PERIOD_WORDS = {'期末余额':'point','期末数':'point','期末':'point','期末账面余额':'point','期末账面价值':'point',
                '本期金额':'flow','本期发生额':'flow','本期数':'flow','本期':'flow','本年累计数':'flow','本年累计':'flow',
                '年初余额':'opening','期初余额':'opening','上年末余额':'opening','上年同期':'previous','上年同期数':'previous'}
TOTALS = {'合计','小计','总计','其他','其它'}
PRIMARY = {'资产负债表':'balance','利润表':'income','损益表':'income','现金流量表':'cashflow','权益变动表':'equity'}
HEADERS = {'项目','项目名称','科目','报表项目','资产','负债和所有者权益','负债和股东权益','类别','分类',
           '债务类别','融资方式','借款类别','款项性质','债券简称','债项名称','账龄','债务类型','融资类型'}
ALIASES = {'资产合计':'资产总计','股东权益合计':'所有者权益合计','所有者权益(或股东权益)合计':'所有者权益合计',
           '归属于母公司股东权益合计':'归属于母公司所有者权益合计','归属于母公司所有者权益':'归属于母公司所有者权益合计',
           '归属于母公司所有者权益(或股东权益)合计':'归属于母公司所有者权益合计',
           '负债和所有者权益(或股东权益)总计':'负债和所有者权益总计','负债和所有者权益合计':'负债和所有者权益总计',
           '负债和所有者权益(或股东权益)合计':'负债和所有者权益总计','负债和股东权益总计':'负债和所有者权益总计',
           '实收资本(或股本)':'实收资本','股本':'实收资本',
           '经营活动现金流量净额':'经营活动产生的现金流量净额','投资活动现金流量净额':'投资活动产生的现金流量净额',
           '筹资活动现金流量净额':'筹资活动产生的现金流量净额'}
FOREIGN = re.compile(r'美元|港[币元]|欧元|日元|英镑|美金|USD|HKD|EUR|GBP|JPY',re.I)
SUBJECT = re.compile(r'(?:编制单位|编报单位|报表主体|核算主体|公司名称)\s*[:：]\s*([^，,；;。]*?)(?=\s*(?:单位[:：]|$))')
COMPANY = re.compile(r'(?:有限责任公司|有限公司|股份公司|集团公司|合伙企业)$')
NUMBER = re.compile(r'^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$')


def compact(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value) if value is not None else ''))


def label_key(value):
    label = re.sub(r'^(?:[一二三四五六七八九十]+[、.]|[(][一二三四五六七八九十0-9]+[)]|\d+[、.]|(?:其中|加|减):)+','',compact(value))
    label = re.sub(r'\([^()]*(?:填列|号填|损失以|亏损以)[^()]*\)$','',label).rstrip(':')
    return ALIASES.get(label,label)


def amount(value):
    s = compact(value).replace('−','-')
    if s.startswith('(') and s.endswith(')'):
        s = '-' + s[1:-1]
    return Decimal(s.replace(',','')) if NUMBER.fullmatch(s) else None


def periods(value):
    result = []
    for m in DATE.finditer(compact(value)):
        year, month = int(m['y']), int(m['m'] or m['iso_m'] or 12)
        try:
            end = date(year,month,int(m['d'] or m['iso_d'] or calendar.monthrange(year,month)[1]))
        except ValueError:
            continue
        token = m[0]
        kind = 'flow' if '年度' in token or re.search(r'年1[-至—–~～]',token) else 'point'
        result.append((end.isoformat(),kind,token))
    return result


def scopes(value):
    value=re.sub(r'归属于?母公司(?:所有者|股东)','',value)
    result = set()
    if '合并' in value:
        result.add('consolidated')
    if re.search(r'母公司|公司本部|发行人本部|本公司本级|单体',value):
        result.add('parent')
    return result


def topic_of(value):
    text = label_key(value)
    for keyword, name in PRIMARY.items():
        if keyword in text:
            return name
    text = re.sub(r'^表?\d+(?:[-.－]\d+)*[:、.]?|^(?:合并口径|母公司口径|合并|母公司)','',text)
    text = re.sub(r'^(?:合并口径|母公司口径|合并|母公司|发行人)','',text)
    text = re.sub(r'(?:情况表|明细表|构成表|情况|明细|构成|表)$','',text)
    if re.fullmatch(r'(?:有息|带息)(?:负债|债务)(?:结构|分类)?',text):
        return '有息债务'
    return text if len(text) > 1 else ''


def checked_path(root, relative, sha):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file() or not sha:
        raise ValueError('financial_source_not_locked')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest() != sha:
            raise ValueError('financial_source_hash_mismatch')
    return path


def word_content(path):
    """Keep the original physical addresses and logical grid columns separately."""
    with ZipFile(path) as archive:
        if archive.getinfo('word/document.xml').file_size > 250_000_000:
            raise ValueError('financial_document_too_large')
        body = xml(archive.read('word/document.xml')).find(q('body'))
    blocks = []
    for index,node in enumerate(body):
        if node.tag == q('p'):
            blocks.append({'index':index,'text':paragraph_text(node)})
        elif node.tag == q('tbl'):
            rows, coords,source_coords = [], [], []
            simple = True
            for tr in node.findall(q('tr')):
                before = tr.find(q('trPr')+'/'+q('gridBefore'))
                offset = int(before.get(q('val'),'0')) if before is not None else 0
                cells = [None] * offset
                physical = [None] * offset
                source_physical=[None]*offset
                for c,tc in enumerate(tr.findall(q('tc'))):
                    span_node = tc.find(q('tcPr')+'/'+q('gridSpan'))
                    span = int(span_node.get(q('val'),'1')) if span_node is not None else 1
                    if span < 1 or span > 16384:
                        raise ValueError('invalid_financial_grid')
                    vertical = tc.find(q('tcPr')+'/'+q('vMerge'))
                    merged = vertical is not None or tc.find(q('tcPr')+'/'+q('hMerge')) is not None
                    nested = tc.find('.//'+q('tbl')) is not None
                    simple &= span == 1 and not (offset or merged or nested)
                    value = '\n'.join(paragraph_text(p) for p in tc.findall(q('p')))
                    cells.extend([value] * span)
                    physical.extend([None if merged or nested else c]*span)
                    source_physical.extend([c]*span)
                rows.append(cells)
                coords.append(physical)
                source_coords.append(source_physical)
            blocks.append(dict(index=index,rows=rows,coords=coords,source_coords=source_coords,
                               simple=simple and len({len(r) for r in rows})==1))
    return blocks


def metadata(lines, issuer, title=''):
    lines = [compact(v) for v in lines if compact(v)]
    entity, scope, unit, topic, stamp = None,None,None,'',None
    for line in [*lines,compact(title)]:
        if not line:
            continue
        declared = SUBJECT.search(line)
        if declared:
            entity = declared[1]
        elif line == issuer or COMPANY.search(line) and len(line)<100:
            entity = line
        elif issuer and line.startswith(issuer) and ('财务报' in line or '审计报告' in line):
            entity = issuer
        marks = scopes(line)
        if marks and len(line)<110 and not re.search(r'[。；]',line):
            scope = next(iter(marks)) if len(marks)==1 else None
        if '子公司' in line or '担保人' in line:
            if len(line)<80 and not re.search(r'[。；]',line):
                scope = None
        if '单位' in line and ('单位:' in line or '单位为' in line or '单位是' in line):
            units = set(UNIT.findall(line))
            if units or FOREIGN.search(line):
                unit = units.pop() if len(units)==1 and not FOREIGN.search(line) else None
        dates = {p[0] for p in periods(line)}
        if dates:
            stamp = dates.pop() if len(dates)==1 else None
        if (len(line)<85 and not UNIT.search(line) and not declared and not dates and line!=entity
                and not re.search('[。；！？]',line) and not re.search('财务报表项目.*附注|财务报表附注',line)):
            topic = topic_of(line) or topic
    return dict(issuer=entity,scope=scope,unit=unit,topic=topic,stamp=stamp)


NOTE_CHAPTER=re.compile(r'^[一二三四五六七八九十]+[、.．]')
NOTE_ITEM=re.compile(r'^[(]([一二三四五六七八九十百]+)[)](.+)')
NOTE_PERIOD=re.compile(r'[“"]?(期末|本期)[”"]?(?:指|为|是)[:：]?(?:自)?([^，,。；;]+)')


def note_tables(blocks,issuer):
    cover=None
    front=[]
    for b in blocks:
        if b['index']>=12:
            break
        line=compact(b.get('text',''))
        if not line:
            continue
        front.append(line)
        if ('财务报表附注' in line or '财务报表' in line or re.fullmatch(r'[(]?(?:19|20)\d{2}年.{0,18}[)]?',line)):
            dates={d for d,_,_ in periods(line)}
            if len(dates)==1:
                cover=dates.pop()
    front_issuer=issuer if any(v==issuer or v.startswith(issuer) and '财务报表' in v for v in front) else None
    section,subject,heading,context='','','',[]
    declared={}
    global_unit=section_unit=None
    for block in blocks:
        if 'text' in block:
            line=compact(block['text'])
            if not line:
                continue
            if NOTE_CHAPTER.match(line):
                section=line
                subject,heading,context='', '', []
                section_unit=None
                declared={}
            elif match:=NOTE_ITEM.match(line):
                subject,heading=match[2],''
                context=[]
            elif re.match(r'^(?:\d+[、.]|[(]\d+[)])',line):
                heading=line
            matches=NOTE_PERIOD.findall(line)
            for name,phrase in matches:
                dates={d for d,_,_ in periods(phrase)}
                if len(dates)==1:
                    declared[name]=dates.pop()
            unit_match=UNIT.search(line)
            if unit_match and not FOREIGN.search(line) and (matches or re.search('除(?:特别|另有)说明|若无特别说明|未特别注明',line)):
                section_unit=unit_match[1]
                if not section:
                    global_unit=section_unit
            context.append(line)
            continue
        scope_line=section if re.search('财务报表|财务信息',section) else ''
        active=metadata([front_issuer or '',scope_line,subject,heading,*context],issuer)
        active['unit']=active['unit'] or section_unit or global_unit
        # A definition of 本期 identifies flows only. Its month cannot date an
        # unrelated balance column. A note-level as-of date can qualify this table.
        local_dates={d for line in context if len(line)<65 and re.match(r'^(?:截至|截止|截至日为)',line)
                     for d,_,_ in periods(line)}
        active['stamp']=next(iter(local_dates)) if len(local_dates)==1 else cover if not local_dates else None
        active['relative_dates']=declared
        if subject:
            active['topic']=topic_of(subject)
            active['subtopic']=topic_of(heading) if heading else ''
        yield block,active
        context=[]


def headers(rows, meta):
    """Return one period per value column. Secondary ratio columns remain separate."""
    for h,row in enumerate(rows[:15]):
        fields = {}
        for c,cell in enumerate(row):
            val = compact(cell)
            if c==0 or not val:
                continue
            parsed = periods(val)
            relative = PERIOD_WORDS.get(val)
            if not parsed and c-1 in fields and re.search(r'占比|比例|比重|%',val):
                fields[c]=fields[c-1]
                continue
            if len(parsed)==1:
                end,kind,_ = parsed[0]
            elif relative and (meta.get('relative_dates',{}).get('期末' if relative in ('point','opening') else '本期') or meta['stamp']):
                end = date.fromisoformat(meta.get('relative_dates',{}).get('期末' if relative in ('point','opening') else '本期') or meta['stamp'])
                if relative=='opening':
                    end,kind = date(end.year-1,12,31),'point'
                elif relative=='previous':
                    end,kind = date(end.year-1,end.month,min(end.day,calendar.monthrange(end.year-1,end.month)[1])),'flow'
                else:
                    kind = relative
                end = end.isoformat()
            else:
                continue
            fields[c]=(end,kind)
        if fields and (compact(row[0]) in HEADERS or not compact(row[0]) or len(fields)>=2):
            first = h+1
            ratios={c for c in fields if re.search('占比|比例|比重|%',compact(row[c]))}
            if first<len(rows) and any(compact(v) in {'金额','余额','占比','比例','占比(%)','比例(%)','账面余额','账面价值'} for v in rows[first][1:]):
                for c in fields:
                    sub = compact(rows[first][c]) if c<len(rows[first]) else ''
                    if any(w in sub for w in ('占比','比例','%')):
                        ratios.add(c)
                    elif sub not in ('','金额','余额','账面余额','账面价值'):
                        ratios.add(c)
                first+=1
            return h,first,fields,ratios
    return None


def ratio_basis(rows,top,first,column,topic):
    heading=''.join(compact(r[column]) for r in rows[top:first] if column<len(r))
    named=re.search(r'占(.{1,35}?)(?:的)?(?:比例|比重|百分比|比率)',heading)
    if named:
        return 'of:'+named[1].removeprefix('同期').removesuffix('的')
    return 'schedule:'+topic if topic and re.search('占比|比例|比重|%',heading) else None


def ratio_value(raw,formatted,heading):
    s=compact(raw)
    if s.endswith('%'):
        return amount(s[:-1])
    n=amount(s)
    if n is None:
        return None
    if formatted:
        return n*100
    return n if '%' in compact(heading) else None


def facts_in_grid(rows,meta,address,issues,percent_cells=None):
    header = headers(rows,meta)
    if not header:
        return []
    top,first,columns,ratios = header
    labels = [i for i,v in enumerate(rows[top]) if compact(v) in HEADERS] or [0]
    facts=[]
    for label_col in labels:
        last = next((i for i in labels if i>label_col),len(rows[top]))
        valid = {c:p for c,p in columns.items() if label_col<c<last}
        duplicate_periods = Counter((p,c in ratios,ratio_basis(rows,top,first,c,meta['topic']) if c in ratios else '') for c,p in valid.items())
        subject_cols = [i for i,v in enumerate(rows[top]) if compact(v) in ('报表主体','核算主体','编制单位','报表口径')]
        for r in range(first,len(rows)):
            row=rows[r]
            name=compact(row[label_col]) if label_col<len(row) else ''
            if not name or len(name)>100 or amount(name) is not None:
                continue
            for c,(end,kind) in valid.items():
                raw=row[c] if c<len(row) else None
                is_ratio=c in ratios
                basis=ratio_basis(rows,top,first,c,meta['topic']) if is_ratio else ''
                unique_period=duplicate_periods[(end,kind),is_ratio,basis]==1
                display=' '.join(str(s[c] or '') for s in rows[top:first] if c<len(s))
                val=ratio_value(raw,(r,c) in (percent_cells or ()),display) if is_ratio else amount(raw)
                if val is None:
                    if isinstance(raw,str) and raw in ('#REF!','#VALUE!','#DIV/0!','#NUM!','#N/A','#NAME?','#NULL!') and address(r,c):
                        issues.append(dict(reason='financial_source_formula_error',source=address(r,c),key=label_key(name),
                                           topic=meta['topic'],period=end,scope=meta['scope'],error=raw))
                    if (compact(raw) in ('','-','—','–','－') and meta['topic'] in PRIMARY.values()
                            and not is_ratio and c<len(row) and unique_period and address(r,c)):
                        issues.append(dict(reason='printed_empty_cell',source=address(r,c),key=label_key(name),
                                           topic=meta['topic'],scope=meta['scope'],issuer=meta['issuer'],
                                           period=end,period_kind=kind,unit=meta['unit']))
                    continue
                local=dict(meta)
                for s in subject_cols:
                    qualifier=compact(row[s]) if s<len(row) else ''
                    if qualifier != meta['issuer'] and scopes(qualifier)!={meta['scope']}:
                        local['issuer']=None
                source=address(r,c)
                if not source:
                    continue
                facts.append(dict(source=source,label=name,key=label_key(name),period=end,period_kind=kind,
                                  scope=local['scope'],issuer=local['issuer'],unit='%' if is_ratio else local['unit'],value=str(val),
                                  topic=local['topic'],subtopic=local.get('subtopic',''),
                                  measure='ratio' if is_ratio else 'amount',ratio_basis=basis,
                                  unique_column=unique_period))
    return facts


def index_sources(root,data,issuer):
    facts,issues=[],[]
    for item in data['materials']:
        rel=item['path']
        if rel==data['baseline_path'] or item.get('editing_baseline') or item.get('role') not in FINANCIAL_ROLES:
            continue
        path=checked_path(root,rel,item.get('sha256'))
        count=len(facts)
        if path.suffix.lower() in ('.xlsx','.xlsm'):
            from openpyxl import load_workbook
            from openpyxl.utils import get_column_letter
            book=load_workbook(path,data_only=True,read_only=True)
            try:
                for sheet in book:
                    if sheet.sheet_state!='visible':
                        continue
                    rows=[]
                    percent_at=set()
                    for r,entries in enumerate(sheet):
                        rows.append(tuple(cell.value for cell in entries))
                        for c,cell in enumerate(entries):
                            if cell.value is not None and '%' in re.sub(r'"[^"]*"|\\.', '',str(cell.number_format)):
                                percent_at.add((r,c))
                    # The statement title may reside in a sheet name or precede the column headings.
                    start=next((i for i,r in enumerate(rows) if any(compact(v) in HEADERS for v in r)
                                and any(periods(v) or compact(v) in PERIOD_WORDS for v in r)),0)
                    subset=rows[start:]
                    intro=[sheet.title,*[v for r in rows[:start] for v in r]]
                    meta=metadata(intro,issuer)
                    printed={name for text in intro for title,name in PRIMARY.items() if title in compact(text)}
                    if len(printed)==1:
                        meta['topic']=printed.pop()
                    def address(r,c):
                        return f'{rel}#xlsx/{quote(sheet.title,safe="")}/{get_column_letter(c+1)}{r+start+1}'
                    printed=facts_in_grid(subset,meta,address,issues,{(r-start,c) for r,c in percent_at if r>=start})
                    from .direct_source_equity import reconcile
                    reconcile(subset,meta,address,printed,issues)
                    facts.extend(printed)
                from .direct_equity_rollforward import add_workbook_proof
                add_workbook_proof(book,issuer,rel,facts,issues)
            finally:
                book.close()
        elif path.suffix.lower()=='.docx':
            for block,active in note_tables(word_content(path),issuer):
                coords=block['coords']
                def address(r,c):
                    return f'{rel}#docx/t/{block["index"]}/{r}/{coords[r][c]}' if coords[r][c] is not None else None
                facts.extend(facts_in_grid(block['rows'],active,address,issues))
                context=[]
        elif path.suffix.lower()=='.pdf':
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                for number,page in enumerate(pdf.pages,1):
                    text=page.extract_text() or ''
                    tables=page.find_tables() if text.strip() else []
                    if not tables:
                        issues.append({'source':f'{rel}#pdf/{number}','reason':'financial_pdf_page_needs_original_review'})
                    for i,table in enumerate(tables):
                        top=table.bbox[1]
                        head=page.crop((0,0,page.width,top)).extract_text() if top>0 else ''
                        facts.extend(facts_in_grid(table.extract(),metadata((head or '').splitlines(),issuer),
                                     lambda r,c:f'{rel}#pdf/{number}/t/{i}/{r}/{c}',issues))
        if len(facts)==count:
            issues.append({'source':rel,'reason':'financial_evidence_not_identified'})
    return facts,issues
