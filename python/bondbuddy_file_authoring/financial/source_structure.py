"""Evidence-preserving source table structure; no project-dependent selectors."""
import copy,re
from .primitives import compact,entity_literal,semantic_text,periods,unit,decimal,account,PRIMARY_ACCOUNTS
from .semantic_rules import STRUCTURE_RULES as RULES,STRUCTURE_VERSION,VOCABULARY,MEASURES,LIMITS,PERIOD_RULES,STATEMENT_ACCOUNTS,ROLE_EQUIVALENCE


def identifier(text):
    value=entity_literal(text)
    return value not in PERIOD_RULES['entity_role_aliases']['values'] and bool(re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],value))


def header_evidence(text,issuer=''):
    if identifier(text) or re.match(r'^(?:编制单位|单位名称)[:：]',compact(text)):return ''
    return semantic_text(text,(issuer,))


def point_header_axes(table):
    issuer=table.get('_identity_issuer','');rule=VOCABULARY['relative_scoped_point']
    if table.get('family') not in rule['families']:return set()
    if re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],semantic_text(table.get('title',''),(issuer,))):return set()
    head=[]
    for row in table['rows']:
        if any(decimal(c['text']) is not None for c in row):break
        head.extend(row)
    grammar=VOCABULARY['composite_scope_header']
    axis=lambda text:bool(re.fullmatch(grammar['label_axis'],text) or re.fullmatch(rule['side_axis'],text))
    axes={c['col'] for c in head if axis(compact(semantic_text(c['text'],(issuer,))))}
    if len(axes)!=1 or any(re.search(RULES['entity_axis']['pattern'],semantic_text(c['text'],(issuer,))) for c in head):return set()
    return axes


def point_header_evidence(text,table):
    """Narrow statement context, never a global entity-identifier exception."""
    issuer=table.get('_identity_issuer','');evidence=header_evidence(text,issuer)
    grammar=VOCABULARY['composite_scope_header'];view=entity_literal(semantic_text(text,(issuer,)))
    if not re.fullmatch(grammar['pattern'],view) or not point_header_axes(table):return evidence
    relative=re.match(PERIOD_RULES['source_report_context']['relative'].removesuffix('$'),view)
    if relative['when'] not in VOCABULARY['relative_scoped_point']['terms']:return evidence
    stated=next(token for token in VOCABULARY['reporting_scope_labels']['values'] if token in view)
    return relative[0]+'-'+stated


def outline(text,issuer=''):
    raw=entity_literal(text);view=semantic_text(raw,(issuer,))
    if identifier(raw) and not re.search(VOCABULARY['named_entity']['pattern'],raw):return None,0
    for pattern,rank in RULES['row_outline']['levels']:
        match=re.match(pattern,view)
        if match:return rank or len(match[1].split('.'))+2,match.end()
    return None,0


def caption_key(text,issuer=''):
    value=re.sub(RULES['continuation']['pattern'],'',semantic_text(text,(issuer,)))
    for dt in reversed(periods(value)):value=value[:dt['span'][0]]+value[dt['span'][1]:]
    for name in ('caption_number','caption_owner','caption_unit'):value=re.sub(VOCABULARY[name]['pattern'],'',value)
    return re.sub(r'[^\w\u4e00-\u9fff]','',value)


def value_state(text):
    if not str(text).strip():return 'blank'
    if re.fullmatch(RULES['dash']['pattern'],compact(text)):return 'dash'
    parsed=decimal(text)
    return 'unparsed' if parsed is None else 'zero' if parsed==0 else 'known'


def source_location(layout,table,field):
    if layout.get('sheet'):
        from openpyxl.utils import get_column_letter
        from urllib.parse import quote
        return f"xlsx/{quote(layout['sheet'],safe='')}/{get_column_letter(field['cell']+1)}{field['row']+1}"
    return f"docx/t/{field.get('_source_block',table['block'])}/{field['row']}/{field['cell']}"


def units(text):
    return set(re.findall(r'(?:金额单位(?:为)?|单位)[:：]?(?:为)?(?:人民币)?(亿元|万元|元)',compact(text)))


def table_unit(table,default=None):
    # A lower level overrides an upper declaration; disagreement within the
    # same level is unresolved rather than selecting whichever appears last.
    name=table.get('_identity_issuer','')
    for level in (' '.join(c['text'] for row in table['rows'] for c in row if not identifier(c['text']) and
                             re.fullmatch(r'\s*(?:金额单位(?:为)?|单位)[:：]?(?:为)?(?:人民币)?(?:亿元|万元|元)\s*',c['text'])),
                  semantic_text(table.get('title',''),(name,)),semantic_text(table.get('context',''),(name,))):
        values=units(level)
        if len(values)>1:return None,'financial_unit_declaration_conflict'
        if values:return next(iter(values)),None
    return table.get('unit') or default,None


def width(table):
    return max((c['col']+c['span'] for row in table['rows'] for c in row),default=0)


def statement_heading(rows,issuer=''):
    for row in rows:
        values={compact(semantic_text(c['text'],(issuer,))) for c in row if c['text'].strip()}
        if len(values)==1:
            value=next(iter(values))
            if re.fullmatch(r'(?:\ue000)*(?:合并|母公司)?(?:资产负债表|利润表|现金流量表)(?:单位[:：]?(?:人民币)?(?:亿元|万元|元))?',value):return value
        if any(decimal(c['text']) is not None for c in row):break
    return None


def logical_tables(layout,parse_columns,default_period=None,default_scope=None,default_unit=None,note_contexts=None):
    result=[];previous=None;gap=[];diagnostics=[];layout['structure_unresolved']=diagnostics
    for block in layout['blocks']:
        if block['kind']!='t':gap.append(block);continue
        table=copy.deepcopy(block)
        for row in table['rows']:
            for c in row:c['_source_block']=block['block']
        u,reason=table_unit(table,default_unit);table['unit']=u
        if reason:table['_structure_unresolved']=reason;diagnostics.append(reason)
        columns,head=parse_columns(table,default_period,default_scope,u)
        marker=bool(re.search(RULES['continuation']['pattern'],semantic_text(table.get('title',''),(table.get('_identity_issuer',''),))))
        if (not marker and previous and note_contexts and note_contexts.get(table['block']) and
            note_contexts.get(table['block'])==note_contexts.get(previous['block']) and
            any(b['kind']=='p' and re.fullmatch(RULES['continuation']['pattern'],compact(b.get('text',''))) for b in gap)):
            marker=True  # The same proved note ancestry bounds this explicit continuation.
        clean_title=re.sub(RULES['continuation']['pattern'],'',table.get('title','')).strip()
        no_new_content=all(not b.get('text','').strip() or b.get('page_break') or
            re.fullmatch(RULES['continuation']['pattern'],compact(b.get('text',''))) for b in gap)
        page_break=any(b.get('page_break') for b in gap)
        names={account(c['text']) for row in table['rows'][head:] for c in row if c['col'] not in columns and c['text'].strip() and decimal(c['text']) is None}
        standard_continuation=previous and bool(columns) and names and names<=STATEMENT_ACCOUNTS.get(previous.get('family'),frozenset())
        candidates=previous and (marker or (not table.get('title') and no_new_content and (page_break or standard_continuation)))
        if candidates:
            prior_cols,prior_head=parse_columns(previous,default_period,default_scope,previous.get('unit'))
            signature=lambda items:{c:tuple(v.get(k) for k in ('period','start','scope','unit','concept','column_members','measurement_path','opening_label','observation_basis')) for c,v in items.items()}
            same_columns=(not columns and head==0) or (bool(columns) and signature(columns)==signature(prior_cols))
            same_title=not clean_title or caption_key(clean_title,table.get('_identity_issuer',''))==caption_key(previous.get('title',''),previous.get('_identity_issuer',''))
            no_new_statement=not statement_heading(table['rows'],table.get('_identity_issuer',''))
            same_unit=not reason and (u is None or previous.get('unit') in (None,u))
            same_scope=table.get('scope') in (None,previous.get('scope'))
            if prior_cols and width(table)==width(previous) and same_columns and same_title and same_unit and same_scope and no_new_statement:
                # With no header at all parse_columns consumes no data rows.
                rows=table['rows'][head:] if columns else table['rows']
                previous['rows'].extend(rows)
                previous.setdefault('parts',[previous['block']]).append(table['block'])
                previous['structure_version']=STRUCTURE_VERSION;gap=[];continue
            diagnostics.append('financial_continuation_evidence_insufficient')
        result.append(table);previous=table;gap=[]
    return result


def header_members(path,title=''):
    path=[n for n in path if not re.match(r'^(?:编制单位|单位名称)[:：]',compact(n['text']))]
    explicit=any(re.search(RULES['member_axis']['pattern'],node['text']) for node in path) or bool(
        re.search(r'按(?:'+RULES['member_axis']['pattern']+')',title))
    if not explicit:return None
    result=[]
    for node in path:
        value=compact(node['text'])
        if identifier(node['text']):
            result.append(entity_literal(node['text']));continue
        for dt in reversed(periods(value)):value=value[:dt['span'][0]]+value[dt['span'][1]:]
        for _,pattern,_,_ in (*MEASURES,*LIMITS):value=re.sub(pattern,'',value)
        value=re.sub(RULES['member_axis']['pattern'],'',value)
        for name in ('caption_owner','caption_unit','header_context'):value=re.sub(VOCABULARY[name]['pattern'],'',value)
        if re.sub(r'[^\w\u4e00-\u9fff]','',value):result.append(entity_literal(value))
    return tuple(result)


def consistent_header_periods(path,issuer=''):
    dated=[]
    for node in path:
        value=header_evidence(node['text'],issuer)
        if identifier(node['text']) or re.search(r'财务报表|财务报告|资产负债表|利润表|现金流量表',value):continue
        values=list({(d.get('start'),d['end']):d for d in periods(value)}.values())
        if values:dated.append(values)
    if not dated:return True
    if len(dated[-1])!=1:return False
    child=dated[-1][0]
    for ancestors in dated[:-1]:
        if any(parent['end']==child['end'] or parent.get('start') and parent['start']<=(child.get('start') or child['end'])<=child['end']<=parent['end'] or
               '年度' in parent['raw'] and parent['end'][:4]==child['end'][:4] for parent in ancestors):continue
        return False
    return True


def row_structure(table,columns,head):
    header={col:' '.join(c['text'] for row in table['rows'][:head] for c in row if c['col']<=col<c['col']+c['span'])
            for col in range(width(table))}
    label_cols=[col for col,text in header.items() if col not in columns and any(re.fullmatch(RULES['label_axis']['pattern'],compact(part)) for part in text.split())]
    if not label_cols:label_cols=sorted(point_header_axes(table)-set(columns))
    entity_cols=[col for col,text in header.items() if col not in columns and re.search(RULES['entity_axis']['pattern'],text) and not re.search(r'编制单位|金额单位',text)]
    stack=[];last=None
    for row in table['rows'][head:]:
        if not row:continue
        label=next((c for c in row if len(label_cols)==1 and c['col']==label_cols[0]),row[0])
        raw=entity_literal(label['text']);name=account(raw)
        if not raw or name in ('项目','科目','类别','金额'):continue
        indent=max(label.get('indent',0),len(label['text'])-len(label['text'].lstrip()))
        rank,prefix=outline(raw,table.get('_identity_issuer',''));token=(raw[prefix:] if rank else raw).strip()
        named=identifier(token) or bool(re.search(VOCABULARY['named_entity']['pattern'],token))
        subset=compact(raw).startswith('其中') and (not named or bool(re.match(r'^其中[:：]',token)))
        if subset:token=re.sub(r'^其中[:：]?','',token).strip()
        if not named:token=account(token)
        level=(indent,rank or 0)
        if rank:
            while stack and stack[-1][0][0]>=indent and stack[-1][2] is None:stack.pop()
        if subset and last and level<=last[0]:level=(last[0][0],last[0][1]+1)
        while stack and stack[-1][0]>=level:stack.pop()
        path=tuple(x[1] for x in stack)+(token,)
        path_plain=not subset and all(not x[3] for x in stack)
        entities=tuple(entity_literal(c['text']) for c in row if c['col'] in entity_cols and c is not label and c['text'].strip())
        for c in row:
            c['_row_label_col']=label['col'];c['_row_members']=(*entities,*path);c['_row_entity_members']=entities;c['_row_path_plain']=path_plain
        if name not in ('合计','总计','小计'):
            stack.append((level,token,rank,subset));last=(level,token)
    return header
