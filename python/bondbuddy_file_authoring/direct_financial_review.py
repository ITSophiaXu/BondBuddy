"""Independent read-only review of original Office bytes.

No plan, expected value, source selection or matcher enters this module.
Only XML reading primitives and versioned accounting vocabulary are shared.
Unknown identity and contradictory original evidence veto a write.
"""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
import re
import time
from zipfile import ZipFile
from lxml import etree as E

from .check import parse_xml, resolve_revisions
from .word_patch import q, paragraph_text
from .financial.primitives import account, compact, decimal, periods, scope, unit, SCALES, PRIMARY_ACCOUNTS, FLOW, ALIASES
from .financial.semantic_rules import VOCABULARY, MEASURES, LIMITS, REVIEW_RULES, REVIEW_VERSION

EQUATIONS=REVIEW_RULES['statement_equations']['equations']


def rounded(value,quantum):
    return (value/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP)*quantum


def _owner(texts, issuer):
    claims={m[1] for text in texts for m in re.finditer(VOCABULARY['publisher_declaration']['pattern'],compact(text))}
    if claims:return next(iter(claims)) if len(claims)==1 else False
    for text in texts:
        value=compact(text)
        if value==issuer:return issuer
        if value.startswith(issuer):
            tail=value[len(issuer):]
            for dt in reversed(periods(tail)):tail=tail[:dt['span'][0]]+tail[dt['span'][1]:]
            tail=re.sub(VOCABULARY['report_title']['pattern'],'',tail)
            if not re.sub(r'[^\w\u4e00-\u9fff]','',tail):return issuer
    titled={m[1] for text in texts if (m:=re.match(REVIEW_RULES['report_entity_title']['pattern'],compact(text)))}
    if titled:return next(iter(titled)) if len(titled)==1 else False
    return None


def _perimeter(title, issuer):
    value=compact(title).replace(issuer,'') if issuer else compact(title)
    for dt in reversed(periods(value)):value=value[:dt['span'][0]]+value[dt['span'][1]:]
    for name in ('caption_number','caption_owner','caption_unit','caption_structure'):
        value=re.sub(VOCABULARY[name]['pattern'],'',value)
    return re.sub(r'[^\w\u4e00-\u9fff]','',value)


def _descriptor(owner, title, label, header, sc, dt, measure_unit):
    """Independent evidence decisions; never consume primary identity objects."""
    title=compact(title);label=compact(label);header=compact(header)
    canonical=account(label)
    base=canonical if canonical in PRIMARY_ACCOUNTS else None
    if base is None:
        candidates=[a for a in PRIMARY_ACCOUNTS if a in title and not any(a!=b and a in b and b in title for b in PRIMARY_ACCOUNTS)]
        if len(candidates)==1:base=candidates[0]
    statement=bool(re.search(r'资产负债表|利润表|现金流量表',title)) and not re.search(r'补充|调节',title)
    analysis=bool(re.search(VOCABULARY['analysis_caption']['pattern'],title))
    supplement=bool(re.search(VOCABULARY['supplement_caption']['pattern'],title))
    role='supplement' if supplement else 'whole' if statement or analysis else 'note'
    level=('subset' if label.startswith('其中') else 'subtotal' if '小计' in label else
           'table_total' if label in ('合计','总计') else 'account' if canonical==base else 'member')
    member=() if level=='account' else (account(label),)
    if re.search(VOCABULARY['named_entity']['pattern'],label):
        member=(re.sub(VOCABULARY['member_number']['pattern'],'',label),)
    measure=None
    for evidence in (header,label,title):
        hits={name for name,pattern,_,_ in MEASURES if re.search(pattern,evidence)}
        if hits:
            measure=next(iter(hits)) if len(hits)==1 else None
            break
    if statement and '资产负债表' in title and measure=='gross' and '账面余额' not in header+label+title:measure='carrying'
    if measure is None and (statement or analysis):measure='flow' if base in FLOW else 'carrying'
    if measure_unit in ('%','倍'):measure='ratio'
    limits=tuple(sorted(name for name,pattern,_,_ in LIMITS if re.search(pattern,header+label+title)))
    if re.search(VOCABULARY['unresolved_exclusion']['pattern'],header+label+title) and 'excluded_special' not in limits:return None
    if not dt.get('end'):return None
    start=(dt.get('start') or dt['end'][:4]+'-01-01') if measure=='flow' else None
    if not all((owner,sc,base,measure,dt.get('end'),measure_unit)):return None
    # Unrecognized column members must not collapse into an account total.
    residual=header
    for date in reversed(periods(residual)):residual=residual[:date['span'][0]]+residual[date['span'][1]:]
    for _,pattern,_,_ in (*MEASURES,*LIMITS):residual=re.sub(pattern,'',residual)
    for name in ('caption_owner','caption_unit','header_context'):residual=re.sub(VOCABULARY[name]['pattern'],'',residual)
    if re.sub(r'[^\w\u4e00-\u9fff]','',residual):return None
    return (owner,sc,base,member,role,'whole_account' if role=='whole' else _perimeter(title,owner),
            measure,level,limits,start,dt['end'],'ratio' if measure_unit in ('%','倍') else 'RMB')


def _cells(table):
    rows=[]
    for row in table.findall(q('tr')):
        result=[];col=0
        for cell in row.findall(q('tc')):
            span=cell.find(q('tcPr')+'/'+q('gridSpan'))
            width=int(span.get(q('val'),'1')) if span is not None else 1
            result.append((col,width,'\n'.join(paragraph_text(p) for p in cell.findall(q('p')))))
            col+=width
        rows.append(result)
    return rows


def _prose_observations(text,bi,owner,current_scope,baseline_periods):
    observations=[]
    paragraph_scope=scope(text) or ('consolidated' if '发行人' in text else current_scope)
    amounts=re.compile(r'([-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?)\s*(亿元|万元|元|%|倍)')
    for clause_match in re.finditer(r'[^。；;]+',text):
        clause=clause_match[0];dates=periods(clause)
        declarations=list(re.finditer(r'([\u4e00-\u9fffA-Za-z]+?)(?:[（(][^）)]*[）)])?(?:分别)?为',clause))
        for index,declaration in enumerate(declarations):
            raw_label=declaration[1].removesuffix('分别')
            suffixes=[a for a in PRIMARY_ACCOUNTS|set(ALIASES) if raw_label.endswith(a)]
            label=max(suffixes,key=len) if suffixes else raw_label
            qualifier=raw_label[:-len(label)]
            if qualifier and not re.fullmatch(REVIEW_RULES['reference_prefix']['pattern'],qualifier):label=raw_label
            stop=declarations[index+1].start() if index+1<len(declarations) else len(clause)
            matches=list(amounts.finditer(clause,declaration.end(),stop))
            local=[d for d in dates if d['span'][1]<=declaration.end()]
            # A local parenthetic date list belongs to this series. Otherwise
            # use its explicit preceding dates, never an adjacent amount.
            annotated=periods(declaration[0])
            if annotated:local=annotated
            if not local and '分别' in declaration[0] and baseline_periods:
                local=[{'end':p,'start':None} if isinstance(p,str) else p for p in baseline_periods]
            for ordinal,match in enumerate(matches):
                candidates=local if '分别' in declaration[0] and len(local)==len(matches) else local[-1:]
                dt=candidates[ordinal] if len(candidates)==len(matches) else candidates[0] if len(candidates)==1 else {}
                tail=clause[declaration.end():match.start()]
                # Arithmetic/change clauses require their own derived identity;
                # literal-reference review cannot certify them as balances.
                derived=bool(re.search(REVIEW_RULES['derived_clause']['pattern'],tail))
                key=_descriptor(owner,'主要财务指标',label,'',paragraph_scope,dt,match[2]) if dt and not derived else None
                parsed=decimal(match[1])
                if parsed is None:continue
                observations.append({'block':bi,'key':key,'value':parsed*SCALES[match[2]],
                    'quantum':SCALES[match[2]]*Decimal(1).scaleb(parsed.as_tuple().exponent),'kind':'prose',
                    'span':(clause_match.start()+match.start(),clause_match.start()+match.end()),
                    'period_claim':(dt.get('start'),dt.get('end')),'unit':match[2]})
    return observations


def scan(root,issuer,headers='',target=False,baseline_periods=()):
    """Extract identity/value observations directly from accepted XML."""
    root=resolve_revisions(parse_xml(E.tostring(root)),True)
    body=root.find(q('body'));paragraphs=[paragraph_text(n) for n in body if n.tag==q('p')]
    owner=issuer if target else _owner([headers,*paragraphs],issuer)
    result=[];prior=[];current_unit=None;current_scope=None;last_statement=None
    for bi,node in enumerate(body):
        if node.tag==q('p'):
            text=paragraph_text(node)
            if unit(text):current_unit=unit(text)
            if scope(text):current_scope=scope(text)
            if text:prior.append(text)
            result.extend(_prose_observations(text,bi,owner,current_scope,baseline_periods))
        elif node.tag==q('tbl'):
            rows=_cells(node)
            title=next((x for x in reversed(prior) if len(x)<150 and '。' not in x),'')
            own=_owner([title,*(x[2] for r in rows[:5] for x in r)],issuer)
            table_owner=own if own is not None else owner
            title_scope=scope(title) or ('consolidated' if '发行人' in title else current_scope)
            measure_unit=unit(title) or current_unit
            columns={};started=False;head_count=0;header={}
            leading=' '.join(x[2] for r in rows[:5] for x in r)
            if re.search(r'资产负债表|利润表|现金流量表',leading):title=leading
            elif not title and last_statement:title=last_statement
            last_statement=title if re.search(r'资产负债表|利润表|现金流量表',title) else None
            if unit(leading):measure_unit=unit(leading)
            for row in rows:
                if started and row and account(row[0][2]) not in ('项目','科目','类别','金额','指标','') and any(decimal(x[2]) is not None for x in row[1:]):break
                for col,width,value in row:
                    for logical in range(col,col+width):
                        header[logical]=header.get(logical,'')+' '+value
                        ds=periods(value)
                        if len({d['end'] for d in ds})==1:columns[logical]=ds[0];started=True
                head_count+=1
                if head_count>=12:break
            data_rows=rows[head_count:]
            complete=all(decimal(value) is not None for row in data_rows for col,width,value in row[1:] if col in columns)
            for ri,row in enumerate(data_rows,head_count):
                if not row:continue
                label=row[0][2]
                for ci,(col,width,value) in enumerate(row[1:],1):
                    parsed=decimal(value)
                    if parsed is None:continue
                    h=header.get(col,'');mu='%' if re.search(r'占比|比例|比重|%',h) else measure_unit
                    if re.search(VOCABULARY['structural_column']['pattern'],h):continue
                    sc=scope(h) or title_scope
                    dt=columns.get(col,{})
                    key=_descriptor(table_owner,title,label,h,sc,dt,mu)
                    scale=SCALES.get(mu,Decimal(1))
                    result.append({'block':bi,'key':key,'value':parsed*scale,
                                   'quantum':scale*Decimal(1).scaleb(parsed.as_tuple().exponent),'kind':'cell',
                                   'row':ri,'cell':ci,'account':account(label),'reconciliation_complete':complete})
            prior=[]
    return result


def read_original(source):
    content=source['content'];name=source['name']
    # Match the bounded Office-read policy before expanding any XML or sheet.
    with ZipFile(BytesIO(content)) as archive:
        if sum(item.file_size for item in archive.infolist())>256*1024*1024:
            raise ValueError('independent_source_expanded_limit')
    if name.lower().endswith('.docx'):
        with ZipFile(BytesIO(content)) as archive:
            headers=' '.join(''.join(parse_xml(archive.read(n)).itertext()) for n in archive.namelist() if re.fullmatch(r'word/header\d+\.xml',n))
            return [(parse_xml(archive.read('word/document.xml')),headers)]
    if name.lower().endswith('.xlsx'):
        from openpyxl import load_workbook
        book=load_workbook(BytesIO(content),data_only=True,read_only=True);documents=[]
        try:
            for sheet in book:
                if sheet.sheet_state!='visible':continue
                root=E.Element(q('document'));body=E.SubElement(root,q('body'));table=None
                for row in sheet:
                    values=[str(c.value) if c.value is not None else '' for c in row]
                    if table is None and not any(compact(v)=='项目' for v in values):
                        for value in values:
                            if value:E.SubElement(E.SubElement(E.SubElement(body,q('p')),q('r')),q('t')).text=value
                        continue
                    if table is None:
                        E.SubElement(E.SubElement(E.SubElement(body,q('p')),q('r')),q('t')).text=sheet.title
                        table=E.SubElement(body,q('tbl'))
                    tr=E.SubElement(table,q('tr'))
                    for value in values:E.SubElement(E.SubElement(E.SubElement(E.SubElement(tr,q('tc')),q('p')),q('r')),q('t')).text=value
                documents.append((root,''))
        finally:book.close()
        return documents
    raise ValueError('independent_source_format_unavailable')


def contradictions(records):
    indexed=defaultdict(list)
    for r in records:
        k=r['key']
        if k and k[3]==() and k[6] in ('carrying','flow') and k[7]=='account' and r['kind']=='cell':
            indexed[(k[0],k[1],k[4],k[5],k[8],k[9],k[10])].append(r)
    failures=set()
    for context,rs in indexed.items():
        for total,parts in EQUATIONS:
            terms=[[r for r in rs if r['key'][2]==a] for a in (total,*parts)]
            if all(len(x)==1 for x in terms):
                values=[x[0] for x in terms]
                if abs(values[0]['value']-sum(x['value'] for x in values[1:]))>sum(x['quantum']/2 for x in values):
                    failures.add((context,total))
    # A note's own explicit grand total is only checked against a complete set
    # of sibling rows with no unknown/blank or nested/whereof members.
    by_table=defaultdict(list)
    for r in records:
        if r['key']:by_table[(r['block'],r['key'][1],r['key'][5],r['key'][6],r['key'][10])].append(r)
    for context,rs in by_table.items():
        totals=[r for r in rs if r['key'][7]=='table_total'];members=[r for r in rs if r['key'][7]=='member']
        if (len(totals)==1 and members and all(r.get('reconciliation_complete') for r in rs) and
            len(rs)==len(members)+1 and len({r['key'][3] for r in members})==len(members)):
            if abs(totals[0]['value']-sum(r['value'] for r in members))>sum(r['quantum']/2 for r in rs):failures.add((context,'sibling_total'))
    return failures


class OriginalReviewer:
    def __init__(self,sources,issuer,baseline_periods=()):
        started=time.perf_counter();self.issuer=compact(issuer);self.index=defaultdict(list);self.errors=[];self.unknown_accounts=set()
        self.reconciliation_conflicts=set()
        self.baseline_periods=tuple(baseline_periods)
        for source in sources or []:
            try:
                for root,headers in read_original(source):
                    records=scan(root,self.issuer,headers)
                    for context,rule in contradictions(records):
                        for record in records:
                            k=record['key']
                            if not k:continue
                            actual=((record['block'],k[1],k[5],k[6],k[10]) if rule=='sibling_total' else
                                    (k[0],k[1],k[4],k[5],k[8],k[9],k[10]))
                            if actual==context:self.reconciliation_conflicts.add(k)
                    for record in records:
                        if record['key']:self.index[record['key']].append(record)
                        elif record.get('account') in PRIMARY_ACCOUNTS:self.unknown_accounts.add(record['account'])
            except Exception:self.errors.append('independent_source_unreadable')
        self.cold_seconds=time.perf_counter()-started

    def verdict(self,record):
        evidence=self.index.get(record['key'],[]) if record['key'] else []
        if not evidence:return 'independent_identity_or_source_unknown'
        if record['key'][2] in self.unknown_accounts:return 'independent_source_identity_incomplete'
        if record['key'] in self.reconciliation_conflicts:return 'independent_source_reconciliation_conflict'
        quantum=max(x['quantum'] for x in evidence)
        if len({rounded(x['value'],quantum) for x in evidence})!=1:return 'independent_source_conflict'
        if record['value']!=rounded(evidence[0]['value'],record['quantum']):return 'independent_value_mismatch'
        return 'independently_verified'

    def certify(self,root):
        return [{**record,'review':self.verdict(record)} for record in scan(root,self.issuer,target=True,baseline_periods=self.baseline_periods)]

    def check(self,before,after,blocks):
        old=scan(before,self.issuer,target=True,baseline_periods=self.baseline_periods)
        new=scan(after,self.issuer,target=True,baseline_periods=self.baseline_periods)
        signature=lambda r:(r['key'],r['value'],r.get('period_claim') if r['key'] is None else None,r.get('unit'))
        unchanged=Counter(signature(r) for r in old if r['block'] in blocks)
        reviewed=0
        for r in new:
            if r['block'] not in blocks:continue
            token=signature(r)
            if unchanged[token]:unchanged[token]-=1;continue
            verdict=self.verdict(r)
            if verdict!='independently_verified':return False,verdict,reviewed
            reviewed+=1
        if contradictions(new)-contradictions(old):return False,'independent_new_reconciliation_conflict',reviewed
        if self.errors:return False,self.errors[0],reviewed
        return (True,'independently_verified',reviewed) if reviewed else (False,'independent_changed_fact_unresolved',0)
