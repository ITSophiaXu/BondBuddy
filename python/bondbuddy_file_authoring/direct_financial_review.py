"""Independent read-only review of original Office bytes.

No plan, expected value, source selection or matcher enters this module.
Only XML reading primitives and versioned accounting vocabulary are shared.
Unknown identity and contradictory original evidence veto a write.
"""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
import copy
import re
import time
from zipfile import ZipFile
from lxml import etree as E

from .check import parse_xml, resolve_revisions
from .word_patch import q, paragraph_text
from .financial.primitives import account, compact, decimal, periods, scope, unit, SCALES, PRIMARY_ACCOUNTS, FLOW, ALIASES,entity_literal,semantic_text,within_declared_name,literal_spans
from .financial.semantic_rules import VOCABULARY, MEASURES, LIMITS, REVIEW_RULES, REVIEW_VERSION, PERIOD_RULES,STRUCTURE_RULES,STATEMENT_ACCOUNTS,ROLE_EQUIVALENCE,NARRATIVE_RULES

EQUATIONS=REVIEW_RULES['statement_equations']['equations']


def _identifier(text):
    value=entity_literal(text)
    return value not in PERIOD_RULES['entity_role_aliases']['values'] and bool(re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],value))


def _outline(text,owner):
    raw=entity_literal(text);value=semantic_text(raw,(owner,))
    if _identifier(raw) and not re.search(VOCABULARY['named_entity']['pattern'],raw):return None,0
    for pattern,rank in STRUCTURE_RULES['row_outline']['levels']:
        match=re.match(pattern,value)
        if match:return rank or len(match[1].split('.'))+2,match.end()
    return None,0


def rounded(value,quantum):
    return (value/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP)*quantum


def _event_date(text,date,owner=None):
    lo,hi=date['span']
    begin=max(text.rfind(mark,0,lo) for mark in '。；;')+1
    ends=[text.find(mark,hi) for mark in '。；;'];end=min([i for i in ends if i>=0]+[len(text)])
    predicate=compact(text[hi:end]).lstrip(',，')
    if isinstance(owner,str) and owner and predicate.startswith(compact(owner)):predicate=predicate[len(compact(owner)):]
    else:predicate=re.sub(PERIOD_RULES['event_actor']['pattern'],'',predicate,count=1)
    return bool(re.search(PERIOD_RULES['event_before']['pattern'],text[begin:lo]) or
                re.search(PERIOD_RULES['event_after']['pattern'],predicate))


def _event_claims(root,blocks,owner):
    claims=Counter();body=root.find(q('body'))
    for bi in blocks:
        for paragraph in body[bi].iter(q('p')):
            text=paragraph_text(paragraph)
            events=[date for date in periods(text) if _event_date(text,date,owner)]
            for date in events:claims[(date.get('start'),date['end'])]+=1
            from .direct_financial_periods import binding_claim
            # The lexer can see only a range's final year. Preserve its first
            # year too, without interpreting that event as financial coverage.
            ranges,_=binding_claim(text,events,(owner,))
            for raw in ranges:claims[('literal_event_range',raw)]+=1
    return claims


def _owner(texts, issuer, publisher_line=False):
    claims={entity_literal(m[1]) for text in texts for m in re.finditer(VOCABULARY['publisher_declaration']['pattern'],entity_literal(text))}
    if claims:return next(iter(claims)) if len(claims)==1 else False
    for text in texts:
        value=entity_literal(text)
        if value==issuer:return issuer
        if value.startswith(issuer):
            tail=value[len(issuer):]
            for dt in reversed(periods(tail)):tail=tail[:dt['span'][0]]+tail[dt['span'][1]:]
            tail=re.sub(VOCABULARY['report_title']['pattern'],'',tail)
            if not re.sub(r'[^\w\u4e00-\u9fff]','',tail):return issuer
    titled={entity_literal(m[1]) for text in texts if (m:=re.match(REVIEW_RULES['report_entity_title']['pattern'],entity_literal(text)))}
    if titled:return next(iter(titled)) if len(titled)==1 else False
    named={entity_literal(t) for t in texts[:1] if publisher_line and re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entity_literal(t)) and entity_literal(t) not in PERIOD_RULES['entity_role_aliases']['values']}
    if named:return next(iter(named)) if len(named)==1 else False
    return None


def _header_reporting_scope(headers,fallback,composite_allowed=False,owners=()):
    possible=None
    grammar=VOCABULARY['composite_scope_header']
    for raw in headers:
        text=entity_literal(semantic_text(raw,owners))
        if re.match(grammar['relative_prefix'],text) and any(label in text for label in VOCABULARY['reporting_scope_labels']['values']):
            if not composite_allowed or re.fullmatch(grammar['pattern'],text) is None:return None
        elif _identifier(text) or re.match(r'^(?:编制单位|单位名称)[:：]',compact(text)):continue
        stated={scope(label) for label in VOCABULARY['reporting_scope_labels']['values'] if label in text}
        if not stated:continue
        if possible is not None and stated-possible:return None
        possible=stated
    if possible is None:return fallback
    return next(iter(possible)) if len(possible)==1 else None


def _perimeter(title, issuer):
    value=compact(title).replace(issuer,'') if issuer else compact(title)
    for dt in reversed(periods(value)):value=value[:dt['span'][0]]+value[dt['span'][1]:]
    for name in ('caption_number','caption_owner','caption_unit','caption_structure'):
        value=re.sub(VOCABULARY[name]['pattern'],'',value)
    return re.sub(r'[^\w\u4e00-\u9fff]','',value)


def _literal_statement_item(title,raw_label,member_path=(),member_entities=(),owner=None):
    """Independent raw row-role evidence; no primary namespace or identity."""
    title=compact(semantic_text(title,(owner,)));raw_label=entity_literal(raw_label)
    canonical=account(raw_label);rule=ROLE_EQUIVALENCE['statement_item_namespace']
    _,prefix=_outline(raw_label,owner);unprefixed=compact(raw_label[prefix:])
    return bool(re.search(r'资产负债表|利润表|现金流量表',title) and canonical not in rule['non_items'] and
        not _identifier(raw_label) and not re.search(VOCABULARY['named_entity']['pattern'],raw_label) and
        not unprefixed.startswith(VOCABULARY['subset_prefix']['value']) and not member_entities and len(member_path or ())<=1 and
        not re.search(rule['metadata'],canonical) and not re.search(rule['unconfirmed_label'],raw_label) and
        not re.search(rule['blocked_title'],title))


def _qualified_statement_item(title,label,path=(),entities=(),owner=None,path_plain=False):
    """Independent original path proof; no primary identity or account selection."""
    if path_plain is not True or len(path or ())<=1 or entities or not _literal_statement_item(title,label,(),(),owner):return None
    if account(path[-1])!=account(label):return None
    vocabulary=ROLE_EQUIVALENCE['statement_item_namespace']
    for part in path:
        if (part in vocabulary['non_items'] or _identifier(part) or re.search(VOCABULARY['named_entity']['pattern'],part) or
            re.search(vocabulary['metadata'],part) or re.search(vocabulary['unconfirmed_label'],part)):return None
    value=semantic_text(title,(owner,))
    families=[name for name,pattern in ROLE_EQUIVALENCE['qualified_statement_path']['families'] if re.search(pattern,value)]
    return families[0] if len(families)==1 else None


def _descriptor(owner, title, label, header, sc, dt, measure_unit,member_path=None,member_entities=(),header_nodes=(),target_analysis=False,path_plain=False,preservation=None,note_context=None,formal_total=False):
    """Independent evidence decisions; never consume primary identity objects."""
    raw_label=entity_literal(label)
    if header_nodes:
        header=' '.join(n for n in header_nodes if not (entity_literal(n) not in PERIOD_RULES['entity_role_aliases']['values'] and re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entity_literal(n))) and not re.match(r'^(?:编制单位|单位名称)[:：]',compact(n)))
    title=compact(semantic_text(title,(owner,)));label=compact(label);header=compact(semantic_text(header,(owner,)))
    canonical=account(label)
    base=canonical if canonical in PRIMARY_ACCOUNTS else None
    if base is None and formal_total:
        from .direct_financial_totals import FORMAL_TOTAL_ACCOUNTS
        if canonical in FORMAL_TOTAL_ACCOUNTS:base=canonical
    stated_flow=bool(re.search(r'利润表|现金流量表',title)) and not re.search(r'补充|调节',title)
    literal_statement_item=base is None and _literal_statement_item(title,raw_label,member_path,member_entities,owner)
    if literal_statement_item:base=canonical
    qualified_statement_item=_qualified_statement_item(title,raw_label,member_path,member_entities,owner,path_plain) if base is None else None
    if qualified_statement_item:base=canonical
    if base is None:
        candidates=[a for a in PRIMARY_ACCOUNTS if a in title and not any(a!=b and a in b and b in title for b in PRIMARY_ACCOUNTS)]
        if len(candidates)==1:base=candidates[0]
    statement=bool(re.search(r'资产负债表|利润表|现金流量表',title)) and not re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],title)
    analysis=bool(re.search(VOCABULARY['analysis_caption']['pattern'],title))
    if (target_analysis and canonical==base and not
        re.search(ROLE_EQUIVALENCE['analysis_named_account']['blocked_caption'],title)):
        analysis=True
    supplement=bool(re.search(VOCABULARY['supplement_caption']['pattern'],title))
    role='supplement' if supplement else 'whole' if statement or analysis else 'note'
    perimeter_title=title
    if (base is None and role=='note' and note_context and
        note_context.get('version')==STRUCTURE_RULES['note_account_ancestry']['version'] and note_context.get('account') in PRIMARY_ACCOUNTS):
        declared={name for name in VOCABULARY['reporting_scope_labels']['values'] if name in title+header+note_context.get('perimeter_title','')+' '.join(note_context.get('scope_claims',()))}
        if len(declared)==1 and sc==('parent' if '母公司' in declared else 'consolidated'):
            base=note_context['account'];perimeter_title=note_context['perimeter_title']
    level=('subset' if label.startswith('其中') else 'subtotal' if '小计' in label else
           'table_total' if label in ('合计','总计') else 'account' if canonical==base else 'member')
    named_label=(_identifier(raw_label) or bool(re.search(VOCABULARY['named_entity']['pattern'],label))) and canonical not in PRIMARY_ACCOUNTS
    if named_label and not re.match(r'^其中[:：]',label):level='member'
    if qualified_statement_item:level='member'
    member=() if level=='account' else (account(label),)
    if named_label:
        member=(re.sub(VOCABULARY['member_number']['pattern'],'',raw_label),)
    if member_entities:level='member'
    if member_path and level in ('member','subset','subtotal','table_total'):
        member=tuple(member_path)
        if member and member[0]==base and not qualified_statement_item:member=member[1:]
        if member_entities:
            member=(*member_entities,*(x for x in member[len(member_entities):] if x!=base))
    if qualified_statement_item:member=(ROLE_EQUIVALENCE['qualified_statement_path']['namespace'],qualified_statement_item,*member)
    column_members=None
    if re.search(STRUCTURE_RULES['member_axis']['pattern'],header) or re.search(r'按(?:'+STRUCTURE_RULES['member_axis']['pattern']+')',title):
        column_members=[]
        for node in header_nodes:
            if re.match(r'^(?:编制单位|单位名称)[:：]',compact(node)):continue
            if entity_literal(node) not in PERIOD_RULES['entity_role_aliases']['values'] and re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entity_literal(node)):
                column_members.append(entity_literal(node));continue
            rest=compact(semantic_text(node,(owner,)))
            for date in reversed(periods(rest)):rest=rest[:date['span'][0]]+rest[date['span'][1]:]
            for _,pattern,_,_ in (*MEASURES,*LIMITS):rest=re.sub(pattern,'',rest)
            rest=re.sub(STRUCTURE_RULES['member_axis']['pattern'],'',rest)
            for name in ('caption_owner','caption_unit','header_context'):rest=re.sub(VOCABULARY[name]['pattern'],'',rest)
            if re.sub(r'[^\w\u4e00-\u9fff]','',rest):column_members.append(entity_literal(rest))
        if column_members:member=(*member,'column',*column_members)
    measure=None
    label_evidence='' if named_label else label
    for evidence in (header,label_evidence,title):
        hits={name for name,pattern,_,_ in MEASURES if re.search(pattern,evidence)}
        if hits:
            measure=next(iter(hits)) if len(hits)==1 else None
            break
    if statement and '资产负债表' in title and measure=='gross' and '账面余额' not in header+label_evidence+title:measure='carrying'
    if measure is None and (statement or analysis):measure='flow' if base in FLOW or statement and stated_flow else 'carrying'
    if measure_unit in ('%','倍'):measure='ratio'
    limits=tuple(sorted(name for name,pattern,_,_ in LIMITS if re.search(pattern,header+label_evidence+title)))
    if dt.get('observation_basis'):
        limits=tuple(sorted((*limits,dt['observation_basis'])))
    if re.search(VOCABULARY['unresolved_exclusion']['pattern'],header+label_evidence+title) and 'excluded_special' not in limits:return None
    if not dt.get('end'):return None
    if measure=='flow' and dt.get('relative_original') and not dt.get('start'):return None
    start=(dt.get('start') or dt['end'][:4]+'-01-01') if measure=='flow' else None
    if not all((owner,sc,dt.get('end'),measure_unit)):return None
    # Unrecognized column members must not collapse into an account total.
    residual=header
    if dt.get('explicit_prior_closing'):
        residual=re.sub(PERIOD_RULES['explicit_prior_closing']['label'],'',residual)
    for date in reversed(periods(residual)):residual=residual[:date['span'][0]]+residual[date['span'][1]:]
    for _,pattern,_,_ in (*MEASURES,*LIMITS):residual=re.sub(pattern,'',residual)
    for name in ('caption_owner','caption_unit','header_context'):residual=re.sub(VOCABULARY[name]['pattern'],'',residual)
    opaque_column=re.sub(r'[^\w\u4e00-\u9fff]','',residual)
    if base is None:
        # This is a raw original-row token, not an incomplete financial key.
        # An inherited parser population remains unconfirmed here.
        vocabulary=ROLE_EQUIVALENCE['statement_item_namespace'];rule=REVIEW_RULES['surviving_original_rows']
        uncertain=' '.join((raw_label,title,header,*(str(v) for v in member)))
        declared={scope(word) for word in VOCABULARY['reporting_scope_labels']['values'] if word in title+header}
        if (preservation is not None and target_analysis and role in rule['roles'] and
            column_members is None and (not opaque_column or not re.search(NARRATIVE_RULES['subset']['pattern'],header)) and member and measure_unit in ('元','万元','亿元','%','倍') and
            canonical not in vocabulary['non_items'] and not re.fullmatch(vocabulary['metadata'],canonical) and
            not re.search(vocabulary['unconfirmed_label'],uncertain) and len(declared)<=1):
            preservation['raw_original_row']={'version':rule['raw_claim_version'],'owner':owner,
                'scope':next(iter(declared)) if declared else None,
                'scope_status':'explicit' if declared else 'unconfirmed','role':role,
                'perimeter':_perimeter(perimeter_title,owner),'members':member,
                'period':(dt.get('start'),dt['end']),'unit':measure_unit,
                'column_claim':entity_literal(opaque_column)}
        return None
    # An uninterpreted column may retain only its exact original literal.
    # It never completes a financial account identity.
    if column_members is None and opaque_column:return None
    if measure is None:
        # This is an opaque raw-document preservation claim, never a financial
        # key. Every dimension except the absent measure must already be known.
        vocabulary=ROLE_EQUIVALENCE['statement_item_namespace']
        uncertain=' '.join((raw_label,title,header,*(str(v) for v in member)))
        if (preservation is not None and role=='note' and level in ('member','subset') and member and
            measure_unit in ('元','万元','亿元') and canonical not in vocabulary['non_items'] and
            not re.fullmatch(vocabulary['metadata'],canonical) and
            not re.search(vocabulary['unconfirmed_label'],uncertain)):
            preservation['preservation_gap']={'version':REVIEW_RULES['original_retention']['pending_state_version'],
                'owner':owner,'scope':sc,'account':base,'members':member,'role':role,
                'perimeter':_perimeter(perimeter_title,owner),'level':level,'limits':limits,
                'period':(dt.get('start'),dt['end']),'currency':'RMB'}
        return None
    return (owner,sc,base,member,role,'whole_account' if role=='whole' else _perimeter(perimeter_title,owner),
            measure,level,limits,start,dt['end'],'ratio' if measure_unit in ('%','倍') else 'RMB')


def _cells(table):
    rows=[]
    for row in table.findall(q('tr')):
        before=row.find(q('trPr')+'/'+q('gridBefore'))
        result=[];col=int(before.get(q('val'),'0')) if before is not None else 0
        for cell in row.findall(q('tc')):
            span=cell.find(q('tcPr')+'/'+q('gridSpan'))
            width=int(span.get(q('val'),'1')) if span is not None else 1
            result.append((col,width,'\n'.join(paragraph_text(p) for p in cell.findall(q('p')))))
            col+=width
        rows.append(result)
    return rows


def _prose_observations(text,bi,owner,current_scope,baseline_periods):
    observations=[]
    paragraph_scope=current_scope
    from .direct_financial_totals import FORMAL_TOTAL_CITATIONS
    amounts=re.compile(r'([-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?)\s*(亿元|万元|元|%|倍)')
    for clause_match in re.finditer(r'[^。；;]+',text):
        clause=clause_match[0];dates=[d for d in periods(clause) if not within_declared_name(clause,d['span'],(owner,))]
        declarations=list(re.finditer(r'([\u4e00-\u9fffA-Za-z\d\s]+?)(?:[（(][^）)]*[）)])?(?:分别)?为',clause))
        for index,declaration in enumerate(declarations):
            raw_label=declaration[1].removesuffix('分别').strip()
            overlap=[d for d in dates if declaration.start(1)<d['span'][1]<=declaration.end(1)]
            if overlap:raw_label=raw_label[max(d['span'][1] for d in overlap)-declaration.start(1):]
            raw_label=re.sub(REVIEW_RULES['reference_amount_suffix']['pattern'],'',raw_label)
            suffixes=[(a,a,False) for a in PRIMARY_ACCOUNTS|set(ALIASES) if raw_label.endswith(a)]
            suffixes.extend((literal,canonical,True) for literal,canonical in FORMAL_TOTAL_CITATIONS if raw_label.endswith(literal))
            label,nominal_label,nominal=(max(suffixes,key=lambda x:len(x[0])) if suffixes else (raw_label,raw_label,False))
            nominal_candidate=nominal
            qualifier=raw_label[:-len(label)]
            owner_end=next((hi for lo,hi in literal_spans(qualifier,(owner,)) if lo==0),0) if nominal_candidate else 0
            names_owner=bool(owner_end) if nominal_candidate else isinstance(owner,str) and bool(owner) and qualifier.startswith(owner)
            qualifier=qualifier[owner_end if nominal_candidate else len(owner):] if names_owner else qualifier
            qualifier_residual=qualifier
            for _,pattern,_,_ in (*MEASURES,*LIMITS):qualifier_residual=re.sub(pattern,'',qualifier_residual)
            if qualifier_residual and not re.fullmatch(REVIEW_RULES['reference_prefix']['pattern'],qualifier_residual):label=raw_label;nominal=False
            elif nominal:label=nominal_label
            stop=declarations[index+1].start() if index+1<len(declarations) else len(clause)
            matches=list(amounts.finditer(clause,declaration.end(),stop))
            local=[d for d in dates if d['span'][1]<=declaration.end() and not _event_date(clause,d,owner)]
            # A local parenthetic date list belongs to this series. Otherwise
            # use its explicit preceding dates, never an adjacent amount.
            annotated=[d for d in periods(declaration[0]) if not within_declared_name(declaration[0],d['span'],(owner,)) and not _event_date(declaration[0],d,owner)]
            if annotated:
                local=[{**d,'span':[i+declaration.start() for i in d['span']]} for d in annotated]
            if not local and '分别' in declaration[0] and baseline_periods:
                local=[{'end':p,'start':None} if isinstance(p,str) else p for p in baseline_periods]
            from .direct_financial_periods import respectively_dates,binding_claim,uncertain_identity
            is_series='分别' in declaration[0] or len(matches)>1 and len(local)>1
            sequence=respectively_dates(clause,local,len(matches),(owner,),point=account(label) not in FLOW) if is_series else None
            ambiguous_series=is_series and sequence is None
            for ordinal,match in enumerate(matches):
                candidates=(sequence or []) if is_series else local[-1:]
                dt=candidates[ordinal] if len(candidates)==len(matches) else candidates[0] if len(candidates)==1 else {}
                reference_context=semantic_text(clause[min(dt.get('span',[declaration.start()])[0],declaration.start()):declaration.start()],(owner,))
                for name in sorted(PRIMARY_ACCOUNTS|set(ALIASES),key=len,reverse=True):reference_context=reference_context.replace(name,'')
                own_scope=scope(qualifier)
                reference_scope=own_scope or scope(reference_context) or paragraph_scope
                if reference_scope is None and ('发行人' in qualifier or '发行人' in reference_context):reference_scope='consolidated'
                if not own_scope and '合并' in reference_context and '母公司' in reference_context:reference_scope=None
                tail=clause[declaration.end():match.start()]
                # Arithmetic/change clauses require their own derived identity;
                # literal-reference review cannot certify them as balances.
                derived=bool(re.search(REVIEW_RULES['derived_clause']['pattern'],tail))
                semantic_qualifier=re.sub(REVIEW_RULES['reference_prefix']['pattern'],'',qualifier)
                promotion_safe=True
                if nominal:
                    from .direct_financial_totals import unquoted_predicate
                    rule=REVIEW_RULES['formal_total_citation']
                    owner_stated=names_owner or any(qualifier.startswith(word) for word in rule['issuer_references'])
                    # A neighboring predicate cannot lend either its owner or
                    # population to this newly classified monetary total.
                    population_words=semantic_text(qualifier,(owner,))
                    declared={scope(word) for word in VOCABULARY['reporting_scope_labels']['values'] if word in population_words}
                    negative_context=semantic_text(clause[:declaration.start()],(owner,))
                    promotion_safe=(owner_stated and unquoted_predicate(clause,declaration.start(),owner) and
                                    (is_series or len(local)==1) and len(declared)==1 and None not in declared and reference_scope in declared and
                                    match[2] in ('元','万元','亿元') and not re.search(r'[（(]',declaration[0]) and
                                    not re.search(rule['subset_prefix_pattern'],negative_context) and
                                    (is_series or not re.search(REVIEW_RULES['point_year_series']['pattern'],semantic_text(clause[:match.start()],(owner,)))))
                key=_descriptor(owner,'主要财务指标',label,semantic_qualifier,reference_scope,dt,match[2],formal_total=nominal) if dt and not derived and promotion_safe else None
                temporal={}
                if ambiguous_series:
                    possible=_descriptor(owner,'主要财务指标',label,semantic_qualifier,reference_scope,local[-1],match[2],formal_total=nominal) if local and not derived and promotion_safe else None
                    temporal={'period_binding_claim':binding_claim(clause,local,(owner,)),
                              'uncertain_identity':uncertain_identity(possible,clause,local,(owner,))}
                if nominal_candidate and key is None:
                    from .direct_financial_totals import incomplete_claim
                    possible_own_name=names_owner or within_declared_name(clause,(declaration.start(),declaration.start()+1),(owner,))
                    entity_prefix=qualifier_residual
                    for word in VOCABULARY['reporting_scope_labels']['values']:entity_prefix=entity_prefix.replace(word,'')
                    if possible_own_name or not _identifier(entity_prefix):
                        # Unknown prefixes remain possible counterevidence;
                        # a distinct literal legal entity cannot supply it.
                        evidence_qualifier='' if possible_own_name and not names_owner else qualifier
                        temporal['incomplete_nominal_claim']=incomplete_claim(owner,nominal_label,evidence_qualifier,declaration[0],local,match[2],clause)
                parsed=decimal(match[1])
                if parsed is None:continue
                observations.append({'block':bi,'key':key,'value':parsed*SCALES[match[2]],**temporal,
                    'quantum':SCALES[match[2]]*Decimal(1).scaleb(parsed.as_tuple().exponent),'kind':'prose',
                    'span':(clause_match.start()+match.start(),clause_match.start()+match.end()),
                    'period_claim':(dt.get('start'),dt.get('end')),'unit':match[2]})
    from .direct_financial_derived import observations as derived_observations
    derived=derived_observations(text,bi,owner,current_scope,_descriptor)
    replaced={r['span'] for r in derived}
    return [r for r in observations if r['span'] not in replaced]+derived


def _original_report_date(root,headers,owner):
    """Independent XML coverage parser; no plan or primary period selector."""
    declarations=[];body=root.find(q('body'));prefix=[]
    for node in body:
        if node.tag==q('tbl'):break
        if node.tag==q('p'):prefix.append(paragraph_text(node))
    rule=PERIOD_RULES['source_report_context']
    for text,header in [(headers,True),*((v,False) for v in prefix)]:
        if _identifier(text):continue
        ds=[d for d in periods(text) if not within_declared_name(text,d['span'],(owner,)) and not _event_date(text,d,owner)]
        if not ds:continue
        rest=text
        for d in reversed(ds):rest=rest[:d['span'][0]]+rest[d['span'][1]:]
        title_rest=rest.replace(owner,'') if isinstance(owner,str) and owner else rest
        if header or re.fullmatch(rule['label'],compact(rest)) or re.search(rule['financial_title'],text) and re.fullmatch(rule['title_tail'],compact(title_rest)):declarations.extend(ds)
    ends={d['end'] for d in declarations}
    starts={d.get('start') or d['end'][:4]+'-01-01' for d in declarations if d.get('start') or '年度' in d['raw']}
    if len(ends)!=1 or len(starts)>1:return None
    return {'end':next(iter(ends)),'start':next(iter(starts)) if starts else None}


def _table_report_date(lines,base,owner):
    """Use a table's own literal coverage; do not borrow an adjacent amount."""
    rule=PERIOD_RULES['source_report_context'];declarations=[]
    for raw in lines:
        if _identifier(raw):continue
        dates=[d for d in periods(raw) if not within_declared_name(raw,d['span'],(owner,)) and not _event_date(raw,d,owner)]
        if not dates:continue
        rest=raw
        for date in reversed(dates):rest=rest[:date['span'][0]]+rest[date['span'][1]:]
        if isinstance(owner,str) and owner:rest=rest.replace(owner,'')
        if re.fullmatch(rule['label'],compact(rest)) or re.search(rule['financial_title'],raw) and re.fullmatch(rule['title_tail'],compact(rest)):declarations.extend(dates)
    if not declarations:return base
    ends={d['end'] for d in declarations};starts={d.get('start') or d['end'][:4]+'-01-01' for d in declarations if d.get('start') or '年度' in d['raw']}
    if len(ends)!=1 or len(starts)>1:return None
    end=next(iter(ends));start=next(iter(starts)) if starts else base.get('start') if base and base.get('end')==end else None
    return {'end':end,'start':start}


def _relative_original_date(text,base):
    closing=PERIOD_RULES['explicit_prior_closing']
    if re.fullmatch(closing['pattern'],compact(text)):
        if not base or not base.get('end'):return None
        from datetime import date
        try:
            year=date.fromisoformat(base['end']).year
            if base.get('start') and base['start']!=date(year,1,1).isoformat():return None
            end=date(year-1,12,31).isoformat()
        except (ValueError,TypeError):return None
        return {'end':end,'start':None,'raw':text,'span':[0,len(text)],'relative_original':True,'explicit_prior_closing':True}
    match=re.fullmatch(PERIOD_RULES['source_report_context']['relative'],compact(text))
    if not match or not base:return None
    from datetime import date,timedelta
    when=match['when'];result={k:base.get(k) for k in ('end','start')}
    if when in PERIOD_RULES['calendar_opening_point']['terms']:
        try:opening=date.fromisoformat(base['end']).replace(month=1,day=1)
        except (ValueError,TypeError):return None
        if base.get('start') and base['start']!=opening.isoformat():return None
        try:result={'end':(opening-timedelta(days=1)).isoformat(),'start':None}
        except OverflowError:return None
    elif when=='期初':
        if not base.get('start'):return None
        result={'end':(date.fromisoformat(base['start'])-timedelta(days=1)).isoformat(),'start':None}
    elif when in ('上期','上年'):
        if not base.get('start') or base['start'][5:]!='01-01':return None
        try:
            result={k:date.fromisoformat(v).replace(year=int(v[:4])-1).isoformat() if v else None for k,v in result.items()}
        except ValueError:return None
    opening_rule=PERIOD_RULES['calendar_opening_point']
    if when in opening_rule['observation_terms']:result['observation_basis']=opening_rule['observation_basis']
    if when=='本年' and not result.get('start'):result['start']=result['end'][:4]+'-01-01'
    return {**result,'raw':text,'span':[0,len(text)],'relative_original':True}


def scan(root,issuer,headers='',target=False,baseline_periods=(),include_empty=False,original_units=None,prose_observer=None):
    """Read accepted semantics while retaining physical tracked-XML addresses."""
    root=parse_xml(E.tostring(root))
    origin='{urn:bondbuddy:independent-physical-origin}'
    # Stamp only this private clone, overwriting any input-supplied marker.
    # Accepting row/paragraph deletions compacts the view, not these addresses.
    for block,node in enumerate(root.find(q('body'))):
        node.set(origin+'block',str(block))
        if node.tag!=q('tbl'):continue
        for row,tr in enumerate(node.findall(q('tr'))):
            tr.set(origin+'row',str(row))
            for cell,tc in enumerate(tr.findall(q('tc'))):tc.set(origin+'cell',str(cell))
    root=resolve_revisions(root,True)
    body=root.find(q('body'));paragraphs=[paragraph_text(n) for n in body if n.tag==q('p')]
    owner=issuer if target else _owner([p for p in [headers,*paragraphs] if p],issuer,True)
    if not target and owner and owner!=issuer:return []
    semantic=lambda value:semantic_text(value,(owner,issuer))
    from .direct_financial_population import accepted_bindings
    population_contexts=accepted_bindings(root,issuer,origin+'block')
    from .direct_financial_notes import source_note_contexts
    note_contexts=source_note_contexts(root,issuer,origin+'block') if not target else {}
    report_period=_original_report_date(root,headers,owner) if not target else None
    source_period=report_period
    def source_coverage_metadata(value):
        if target:return False
        text=semantic(value);dates=periods(text)
        if not dates or any(_event_date(text,d,owner) for d in dates):return False
        if source_period and any(d['end']!=source_period['end'] or
            d.get('start') and d['start']!=source_period.get('start') for d in dates):return False
        # A conflicting pure coverage line is still metadata. Preserve the
        # observed purpose so this unbound source can veto a possible peer.
        for date in reversed(dates):text=text[:date['span'][0]]+text[date['span'][1]:]
        return bool(re.fullmatch(PERIOD_RULES['source_report_context']['label'],compact(text)))
    result=[];prior=[];current_unit=None;current_scope=None;previous=None;gap_page=False;financial_purpose=False;scope_cache={}
    for logical_bi,node in enumerate(body):
        bi=int(node.get(origin+'block',str(logical_bi)))
        if node.tag==q('p'):
            text=paragraph_text(node)
            if re.match(r'第[一二三四五六七八九十]+[章节]',compact(text)):financial_purpose='财务' in text
            if unit(semantic(text)):current_unit=unit(semantic(text))
            if scope(semantic(text)) and len(text)<150 and '。' not in text:current_scope=scope(semantic(text))
            if text:prior.append(text)
            gap_page=gap_page or any(n.tag==q('lastRenderedPageBreak') or n.tag==q('br') and n.get(q('type'))=='page' for n in node.iter())
            result.extend((prose_observer or _prose_observations)(text,bi,owner,current_scope,baseline_periods))
        elif node.tag==q('tbl'):
            if not target:source_period=_table_report_date(prior,report_period,owner)
            rows=_cells(node)
            metadata=VOCABULARY['caption_metadata']
            title=next((x for x in reversed(prior) if len(x)<150 and '。' not in x and
                        not re.match(metadata['publisher_field'],compact(x)) and
                        not re.fullmatch(metadata['unit_field'],compact(x)) and not source_coverage_metadata(x)),'')
            # Metadata does not name the report purpose, but all explicit
            # publisher declarations still constrain the table's owner.
            publisher_lines=[x for x in prior if re.match(metadata['publisher_field'],compact(x))]
            own=_owner([title,*publisher_lines,*(x[2] for r in rows[:5] for x in r)],issuer)
            caption_owner=_owner([title],issuer)
            if caption_owner is not None and own is not None and caption_owner!=own:own=False
            table_owner=own if own is not None else owner
            title_scope=scope(semantic(title)) or ('consolidated' if '发行人' in semantic(title) else current_scope)
            if target and financial_purpose and table_owner==issuer and title_scope is None:title_scope='consolidated'
            measure_unit=unit(semantic(title)) or current_unit
            if target and measure_unit is None and original_units:
                ident=re.search(r'表\s*\d+(?:\s*[-—]\s*\d+)+',title)
                labels=tuple(sorted(account(row[0][2]) for row in rows if row and account(row[0][2]) not in ('项目','科目','类别','指标','')))
                evidence=original_units.get((compact(ident[0]),labels),set()) if ident else set()
                if len(evidence)==1:measure_unit=next(iter(evidence))
            columns={};relative_conflicts=set();started=False;head_count=0;header={};header_nodes=defaultdict(list)
            for candidate in rows:
                names={compact(semantic(value)) for _,_,value in candidate if value.strip()}
                if len(names)==1 and re.fullmatch(r'(?:\ue000)*(?:合并|母公司)?(?:资产负债表|利润表|现金流量表)',next(iter(names))):
                    title=next(iter(names));break
                if any(decimal(value) is not None for _,_,value in candidate):break
            stated_units={unit(value) for r in rows for _,_,value in r if re.fullmatch(r'\s*(?:金额单位|单位)[:：]?(?:人民币)?(?:亿元|万元|元)\s*',value)}
            if len(stated_units)>1:measure_unit=None
            elif stated_units:measure_unit=next(iter(stated_units))
            point_headers=[]
            for raw_row in rows:
                if any(decimal(v) is not None for _,_,v in raw_row):break
                point_headers.extend(raw_row)
            point_grammar=VOCABULARY['composite_scope_header']
            point_axis=lambda v:bool(re.fullmatch(point_grammar['label_axis'],v) or re.fullmatch(VOCABULARY['relative_scoped_point']['side_axis'],v))
            point_axes={c for c,_,v in point_headers if point_axis(compact(semantic(v)))}
            point_allowed=(table_owner==issuer and bool(re.search(r'资产负债表',semantic(title))) and
                not re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],semantic(title)) and
                len(point_axes)==1 and not any(re.search(STRUCTURE_RULES['entity_axis']['pattern'],semantic(v)) for _,_,v in point_headers))
            def point_relative(value,current_only=True):
                normalized=entity_literal(semantic(value))
                if not point_allowed or not re.fullmatch(point_grammar['pattern'],normalized):return None
                found=re.match(PERIOD_RULES['source_report_context']['relative'].removesuffix('$'),normalized)
                if not found:return None
                if not current_only or found['when'] in VOCABULARY['relative_scoped_point']['terms']:return found[0]
                if (not target and found['when'] in PERIOD_RULES['calendar_opening_point']['observation_terms'] and
                    _relative_original_date(found[0],source_period) is not None):return found[0]
                return None
            flow_rule=VOCABULARY['relative_scoped_flow']
            flow_axes={c for c,_,v in point_headers if re.fullmatch(point_grammar['label_axis'],compact(semantic(v)))}
            flow_allowed=(not target and table_owner==issuer and source_period and source_period.get('start') and
                bool(re.search(flow_rule['statement_title'],semantic(title))) and
                not re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],semantic(title)) and
                len(flow_axes)==1 and not any(re.search(STRUCTURE_RULES['entity_axis']['pattern'],semantic(v)) for _,_,v in point_headers))
            def flow_relative(value):
                normalized=entity_literal(semantic(value))
                if not flow_allowed or not re.fullmatch(point_grammar['pattern'],normalized):return None
                found=re.match(PERIOD_RULES['source_report_context']['relative'].removesuffix('$'),normalized)
                return found[0] if found else None
            from .direct_financial_income import format_evidence
            for row in rows:
                if not started and any(decimal(x[2]) is not None for x in row):break
                label_axes=[col for col,h in header.items() if col not in columns and any(re.fullmatch(STRUCTURE_RULES['label_axis']['pattern'],compact(part)) for part in h.split())]
                if not label_axes and point_allowed:label_axes=sorted(point_axes-set(columns))
                row_label=next((value for col,_,value in row if len(label_axes)==1 and col==label_axes[0]),row[0][2] if row else '')
                dated_values=[value for col,_,value in row if col in columns]
                known_state=lambda value:decimal(value) is not None or not value.strip() or bool(re.fullmatch(STRUCTURE_RULES['dash']['pattern'],value.strip()))
                if started and row_label.strip() and account(row_label) not in ('项目','科目','类别','金额','指标','') and dated_values and all(known_state(value) for value in dated_values):break
                # A nonnumeric first amount must not be consumed as another
                # header when the complete original income format proves its
                # account axis. Its missing period remains missing evidence.
                if (not started and not target and len(label_axes)==1 and
                    account(row_label)==ROLE_EQUIVALENCE['ordinary_income_topline_total']['source'] and
                    all(known_state(value) for col,_,value in row if col!=label_axes[0]) and
                    not any(re.search(STRUCTURE_RULES['entity_axis']['pattern'],h) for h in header.values()) and
                    format_evidence(title,rows,label_axes[0],table_owner,_outline,node)):break
                for col,width,value in row:
                    for logical in range(col,col+width):
                        header[logical]=header.get(logical,'')+' '+value
                        header_nodes[logical].append(value)
                        is_name=entity_literal(value) not in PERIOD_RULES['entity_role_aliases']['values'] and re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entity_literal(value))
                        ds=[d for d in periods(value) if not is_name and not within_declared_name(value,d['span'],(table_owner,issuer)) and not _event_date(value,d,table_owner)]
                        if len({d['end'] for d in ds})==1:columns[logical]=ds[0];started=True
                        elif not target:
                            relative=_relative_original_date(point_relative(value) or flow_relative(value) or value,source_period)
                            if relative:
                                explicit=columns.get(logical)
                                if explicit and explicit['end']!=relative['end']:columns.pop(logical);relative_conflicts.add(logical)
                                else:
                                    columns[logical]=explicit or relative
                                    if relative.get('observation_basis'):
                                        columns[logical]={**columns[logical],'observation_basis':relative['observation_basis']}
                                    started=True
                head_count+=1
                if head_count>=12:break
            header_invalid=False
            for col in list(columns):
                ancestors=[]
                for value in header_nodes[col]:
                    is_name=entity_literal(value) not in PERIOD_RULES['entity_role_aliases']['values'] and re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entity_literal(value))
                    if is_name or re.search(r'财务报表|财务报告|资产负债表|利润表|现金流量表|^(?:编制单位|单位名称)[:：]',value):continue
                    dates=list({(d.get('start'),d['end']):d for d in periods(value)}.values())
                    if dates:ancestors.append(dates)
                invalid=False
                if ancestors:
                    if len(ancestors[-1])!=1:invalid=True
                    else:
                        child=ancestors[-1][0]
                        for level in ancestors[:-1]:
                            consistent=any(parent['end']==child['end'] or
                                parent.get('start') and parent['start']<=(child.get('start') or child['end'])<=child['end']<=parent['end'] or
                                '年度' in parent['raw'] and parent['end'][:4]==child['end'][:4] for parent in level)
                            if not consistent:invalid=True
                if invalid:columns.pop(col);header_invalid=True
            marker=bool(re.search(STRUCTURE_RULES['continuation']['pattern'],semantic(title)))
            def caption(value):
                value=re.sub(STRUCTURE_RULES['continuation']['pattern'],'',semantic(value))
                for date in reversed(periods(value)):value=value[:date['span'][0]]+value[date['span'][1]:]
                for name in ('caption_number','caption_owner','caption_unit'):value=re.sub(VOCABULARY[name]['pattern'],'',value)
                return re.sub(r'[^\w\u4e00-\u9fff]','',value)
            current_width=max((c+w for r in rows for c,w,_ in r),default=0)
            names={account(value) for r in rows[head_count:] for col,_,value in r if col not in columns and value.strip() and decimal(value) is None}
            prior_role=({'资产负债表':'balance','利润表':'income','现金流量表':'cash'}.get(caption(previous['title'])) if previous else None)
            standard_continuation=bool(columns) and names and names<=STATEMENT_ACCOUNTS.get(prior_role,frozenset()) and not prior
            continuation=(previous and not header_invalid and (marker or not title and (gap_page or standard_continuation)) and current_width==previous['width'] and
                (not caption(title) or caption(title)==caption(previous['title'])) and
                (not columns or {c:(d.get('start'),d['end']) for c,d in columns.items()}==previous['periods']) and
                measure_unit in (None,previous['unit']) and title_scope in (None,previous['scope']) and len(stated_units)<=1 and table_owner==previous['owner'])
            if continuation:
                title=previous['title'];title_scope=previous['scope'];measure_unit=previous['unit']
                if not columns:columns=previous['columns'];header=previous['header'];header_nodes=previous['header_nodes'];head_count=0
                stack=list(previous['stack']);last=previous['last']
            else:stack=[];last=None
            logical_block=previous['logical_block'] if continuation else bi
            data_rows=rows[head_count:]
            complete=all(decimal(value) is not None for row in data_rows for col,width,value in row if col in columns)
            label_cols=[col for col,h in header.items() if col not in columns and any(re.fullmatch(STRUCTURE_RULES['label_axis']['pattern'],compact(part)) for part in h.split())]
            if not label_cols and point_allowed:label_cols=sorted(point_axes-set(columns))
            entity_cols=[col for col,h in header.items() if col not in columns and re.search(STRUCTURE_RULES['entity_axis']['pattern'],h) and not re.search(r'编制单位|金额单位',h)]
            income_format=(format_evidence(title,data_rows,label_cols[0],table_owner,_outline,node,head_count)
                           if not target and len(label_cols)==1 and not entity_cols else None)
            physical_rows=node.findall(q('tr'))
            section_unknown=False
            for ri,row in enumerate(data_rows,head_count):
                if not row:continue
                label_item=next((x for x in row if len(label_cols)==1 and x[0]==label_cols[0]),row[0]);label=label_item[2]
                if account(label) in ('项目','科目','类别','金额'):
                    for col,_,value in row:
                        ds=periods(value)
                        if ds and (col not in columns or any(d['end']!=columns[col]['end'] for d in ds)):section_unknown=True
                    continue
                if not label.strip():
                    for col,_,value in row:
                        actual={name for name,pattern,_,_ in MEASURES if re.search(pattern,value)}
                        original={name for name,pattern,_,_ in MEASURES if re.search(pattern,header.get(col,''))}
                        if actual and actual!=original:section_unknown=True
                    continue
                label_index=row.index(label_item);cell=physical_rows[ri].findall(q('tc'))[label_index]
                ind=cell.find('.//'+q('pPr')+'/'+q('ind'))
                indent=max(int(ind.get(q('left'),ind.get(q('start'),'0'))) if ind is not None else 0,len(label)-len(label.lstrip()))
                named=_identifier(label) or bool(re.search(VOCABULARY['named_entity']['pattern'],label))
                subset=compact(label).startswith('其中') and (not named or bool(re.match(r'^其中[:：]',compact(label))))
                rank,prefix=_outline(label,table_owner);level=(indent,rank or 0)
                if rank:
                    while stack and stack[-1][0][0]>=indent and stack[-1][2] is None:stack.pop()
                if subset and last and level<=last[0]:level=(last[0][0],last[0][1]+1)
                while stack and stack[-1][0]>=level:stack.pop()
                token=(entity_literal(label)[prefix:] if rank else entity_literal(label)).strip()
                if subset:token=re.sub(r'^其中[:：]?','',token).strip()
                if not named:token=account(token)
                entities=tuple(entity_literal(value) for col,_,value in row if col in entity_cols and col!=label_item[0] and value.strip())
                path=(*entities,*(entry[1] for entry in stack),token)
                path_plain=not subset and all(not entry[3] for entry in stack)
                if account(label) not in ('合计','总计','小计'):stack.append((level,token,rank,subset));last=(level,token)
                for ci,(col,width,value) in enumerate(row):
                    if col==label_item[0]:continue
                    parsed=decimal(value)
                    state='blank' if not value.strip() else 'dash' if re.fullmatch(STRUCTURE_RULES['dash']['pattern'],value.strip()) else None
                    if parsed is None and not (include_empty and state):continue
                    h=header.get(col,'');mu='%' if re.search(r'占比|比例|比重|%',h) else measure_unit
                    if re.search(VOCABULARY['structural_column']['pattern'],h):continue
                    grammar=VOCABULARY['composite_scope_header']
                    account_axes={c for c,values in header_nodes.items() if any(re.fullmatch(grammar['label_axis'],compact(v)) for v in values)}
                    if not account_axes and point_allowed:account_axes=point_axes
                    composite_allowed=(bool(re.search(grammar['statement_title'],semantic(title))) and
                        not re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],semantic(title)) and
                        len(account_axes)==1 and not entity_cols)
                    sc=_header_reporting_scope(header_nodes.get(col,()),title_scope,composite_allowed,(table_owner,issuer))
                    dt=columns.get(col,{}) if col not in relative_conflicts else {}
                    semantic_headers=[point_relative(v) or flow_relative(v) or v for v in header_nodes.get(col,())]
                    preservation={}
                    key=_descriptor(table_owner,title,label,h,sc,dt,mu,path,entities,semantic_headers,target and financial_purpose,path_plain,preservation,note_contexts.get(bi))
                    comparisons=[point_relative(v,False) or flow_relative(v) for v in header_nodes.get(col,())]
                    comparisons=[re.fullmatch(PERIOD_RULES['source_report_context']['relative'],v) for v in comparisons if v]
                    comparison_only=(comparisons and all(m['when'] in VOCABULARY['relative_scoped_point']['comparison_terms'] for m in comparisons) and
                        not any(periods(semantic(v)) for v in header_nodes.get(col,())))
                    excluded_end=source_period['end'] if source_period and comparison_only else None
                    unresolved_account=key[2] if key else account(label)
                    if section_unknown:key=None;preservation={}
                    scale=SCALES.get(mu,Decimal(1))
                    # A pre-existing key cannot hide contradictory raw scope
                    # declarations when deciding whether it may veto retention.
                    scope_context=(title,tuple(header_nodes.get(col,())))
                    declared=scope_cache.get(scope_context)
                    if declared is None:
                        declared=frozenset(scope(label) for raw in (title,*header_nodes.get(col,()))
                                  if not _identifier(semantic(raw)) and not re.match(r'^(?:编制单位|单位名称)[:：]',compact(raw))
                                  for label in VOCABULARY['reporting_scope_labels']['values'] if label in semantic(raw))
                        scope_cache[scope_context]=declared
                    if len(declared)>1:preservation['preservation_scope_conflict']=True
                    context=population_contexts.get(bi) or {}
                    if (target and not declared and key is None and preservation.get('preservation_gap') and
                        context.get('status')=='proven'):
                        # Only the pending preservation claim may replace the
                        # legacy implicit scope. No financial key is supplied.
                        preservation['preservation_gap']['scope']=context['scope']
                    if not target:
                        context=({'version':REVIEW_RULES['original_population_context']['version'],'status':'proven','scope':next(iter(declared))}
                                 if len(declared)==1 else {'version':REVIEW_RULES['original_population_context']['version'],'status':'ambiguous','scope':None}
                                 if declared else population_contexts.get(bi))
                        if context:preservation['preservation_population_context']=context
                    result.append({'block':bi,'key':key,'value':parsed*scale if parsed is not None else None,**preservation,
                                   'unit':mu,'scope_claim':sc,'excluded_current_end':excluded_end,
                                   'logical_table':logical_block,
                                   'period_claim':(dt.get('start'),dt.get('end')),
                                   'header_claim':tuple(header_nodes.get(col,())),
                                   'label_claim':entity_literal(label),
                                   'row_member_path':path,
                                   'row_path_plain':path_plain,
                                   'literal_statement_item':_literal_statement_item(title,label,path,entities,table_owner) or bool(_qualified_statement_item(title,label,path,entities,table_owner,path_plain)),
                                   **({'ordinary_income_format':income_format} if income_format and account(label)==ROLE_EQUIVALENCE['ordinary_income_topline_total']['source'] else {}),
                                   'quantum':scale*Decimal(1).scaleb(parsed.as_tuple().exponent if parsed is not None else -2),'kind':'cell',
                                   **({'source_state':state} if parsed is None else {}),
                                   'row':int(physical_rows[ri].get(origin+'row',str(ri))),
                                   'cell':int(physical_rows[ri].findall(q('tc'))[ci].get(origin+'cell',str(ci))),'account':unresolved_account if section_unknown else account(label),'reconciliation_complete':complete})
            previous={'title':title,'width':current_width,'periods':{c:(d.get('start'),d['end']) for c,d in columns.items()},
                'columns':columns,'header':header,'header_nodes':header_nodes,'scope':title_scope,'unit':measure_unit,'owner':table_owner,'stack':stack,'last':last,'logical_block':logical_block}
            prior=[];gap_page=False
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
    records=[r for r in records if r.get('value') is not None]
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
        if r['key']:by_table[(r.get('logical_table',r['block']),r['key'][1],r['key'][5],r['key'][6],r['key'][10])].append(r)
    for context,rs in by_table.items():
        totals=[r for r in rs if r['key'][7]=='table_total'];members=[r for r in rs if r['key'][7]!='table_total']
        path=lambda r:tuple(r.get('row_member_path',r['key'][3]))
        contains=lambda parent,child:len(path(parent))<len(path(child)) and path(child)[:len(path(parent))]==path(parent)
        roots=[r for r in members if not any(other is not r and contains(other,r) for other in members)]
        exhaustive=(roots and all(r['key'][7]=='member' for r in roots) and
                    all(r['key'][7]=='member' or any(contains(parent,r) for parent in roots) for r in members))
        if (len(totals)==1 and exhaustive and all(r.get('reconciliation_complete') for r in rs) and
            len({r['key'][3] for r in members})==len(members)):
            inputs=[totals[0],*roots]
            if abs(totals[0]['value']-sum(r['value'] for r in roots))>sum(r['quantum']/2 for r in inputs):failures.add((context,'sibling_total'))
    return failures


class OriginalReviewer:
    def __init__(self,sources,issuer,baseline_periods=()):
        started=time.perf_counter();self.issuer=entity_literal(issuer);self.index=defaultdict(list);self.errors=[];self.unknown_accounts=set();self.unknown_account_scopes=defaultdict(set);self.unknown_account_claims=defaultdict(set)
        self.reconciliation_conflicts=set();self.states=defaultdict(list);self.uncertain_literal_claims=[];self.incomplete_nominal_claims=[]
        self.preservation_source_records=[]
        populations=defaultdict(lambda:defaultdict(set));population_keys=defaultdict(set);display_batches=[]
        self.baseline_periods=tuple(baseline_periods)
        for source_ordinal,source in enumerate(sources or []):
            try:
                for sheet_ordinal,(root,headers) in enumerate(read_original(source)):
                    from .direct_financial_income import expand_source_evidence
                    raw_records=scan(root,self.issuer,headers,include_empty=True)
                    display_batches.append(raw_records)
                    self.incomplete_nominal_claims.extend(r['incomplete_nominal_claim'] for r in raw_records if r.get('incomplete_nominal_claim'))
                    self.preservation_source_records.extend(r for r in raw_records if r['kind']=='cell')
                    records=expand_source_evidence(raw_records)
                    for record in records:
                        k=record['key']
                        if k and k[4]=='note':
                            context=(*k[:3],*k[4:7],*k[8:])
                            populations[context][(source_ordinal,sheet_ordinal,record.get('logical_table',record['block']))].add((k[3],k[7]))
                            population_keys[context].add(k)
                    for context,rule in contradictions(records):
                        for record in records:
                            k=record['key']
                            if not k:continue
                            actual=((record.get('logical_table',record['block']),k[1],k[5],k[6],k[10]) if rule=='sibling_total' else
                                    (k[0],k[1],k[4],k[5],k[8],k[9],k[10]))
                            if actual==context:self.reconciliation_conflicts.add(k)
                    for record in records:
                        if record.get('uncertain_identity'):self.uncertain_literal_claims.append(record['uncertain_identity'])
                        if record['key'] and record.get('source_state'):self.states[record['key']].append(record)
                        elif record['key']:self.index[record['key']].append(record)
                        elif (record.get('value') is not None or record.get('source_state') and record.get('equivalence_rule')) and (record.get('account') in PRIMARY_ACCOUNTS or record.get('literal_statement_item')):
                            self.unknown_accounts.add(record['account'])
                            self.unknown_account_scopes[record['account']].add(record.get('scope_claim'))
                            self.unknown_account_claims[record['account']].add((record.get('scope_claim'),record.get('excluded_current_end')))
            except Exception:self.errors.append('independent_source_unreadable')
        from .direct_financial_display import source_groups
        self.display_source_groups=source_groups(display_batches)
        self.population_views=populations
        self.formulas=None;self.original_units={}
        self.cold_seconds=time.perf_counter()-started

    def bind_original(self,root):
        from .direct_financial_formula import OriginalFormulas
        started=time.perf_counter()
        records=scan(root,self.issuer,target=True,baseline_periods=self.baseline_periods,include_empty=True)
        self.formulas=OriginalFormulas(self,root,records)
        evidence=defaultdict(set);body=root.find(q('body'))
        for r in records:
            if r['kind']!='cell' or r.get('unit') not in ('元','万元','亿元'):continue
            bi=r['block'];title=paragraph_text(body[bi-1]) if bi and body[bi-1].tag==q('p') else ''
            ident=re.search(r'表\s*\d+(?:\s*[-—]\s*\d+)+',title)
            if not ident:continue
            labels=tuple(sorted(account(row[0][2]) for row in _cells(body[bi]) if row and account(row[0][2]) not in ('项目','科目','类别','指标','')))
            evidence[(compact(ident[0]),labels)].add(r['unit'])
        self.original_units=dict(evidence)
        self.retention_original=copy.deepcopy(root);self.retention_records=records
        from .direct_financial_display import source_groups
        self.display_original_groups=source_groups([records])
        self.cold_seconds+=time.perf_counter()-started

    def lookup(self,key):
        found=self.index.get(key,[])
        if found:return found
        value=self.formulas.value(key) if self.formulas and key else None
        return [{'key':key,'value':value,'quantum':Decimal('0.01')}] if value is not None else []

    def source_identity_incomplete(self,key):
        # An unknown scope may still be this fact; an explicitly different
        # scope cannot shadow it. This never approves an incomplete fact.
        if not key:return False
        from .direct_financial_totals import possible_claim as nominal_possible_claim
        if any(nominal_possible_claim(claim,key) for claim in self.incomplete_nominal_claims):return True
        claims=self.unknown_account_claims.get(key[2])
        if claims is None:claims={(s,None) for s in self.unknown_account_scopes.get(key[2],())}
        if any(s in (None,key[1]) and (excluded is None or excluded!=key[10]) for s,excluded in claims):return True
        from .direct_financial_periods import possible_claim
        return any(possible_claim(claim,key) for claim in self.uncertain_literal_claims)

    def verdict(self,record):
        if record.get('derivation'):
            from .direct_financial_derived import review
            return review(record,self)
        if record['key'] in self.reconciliation_conflicts:return 'independent_source_reconciliation_conflict'
        if self.states.get(record['key']) and self.index.get(record['key']):return 'independent_source_state_conflict'
        if record.get('source_state'):
            states={r['source_state'] for r in self.states.get(record['key'],[])}
            return 'independently_verified' if states=={record['source_state']} else 'independent_source_state_unconfirmed'
        evidence=self.lookup(record['key']) if record['key'] else []
        if not evidence:return 'independent_identity_or_source_unknown'
        if (record.get('kind')=='cell' and
            any(r.get('equivalence_rule')==ROLE_EQUIVALENCE['ordinary_income_topline_total']['version'] for r in evidence) and
            tuple(record.get('row_member_path',()))!=(record['key'][2],)):
            return 'independent_equivalent_target_hierarchy_unconfirmed'
        if self.source_identity_incomplete(record['key']):return 'independent_source_identity_incomplete'
        if record['key'] in self.reconciliation_conflicts:return 'independent_source_reconciliation_conflict'
        quantum=max(x['quantum'] for x in evidence)
        if len({rounded(x['value'],quantum) for x in evidence})!=1:return 'independent_source_conflict'
        if record['value']!=rounded(evidence[0]['value'],record['quantum']):return 'independent_value_mismatch'
        return 'independently_verified'

    def prose_observations(self,text,block,owner,current_scope,baseline_periods):
        """Memoize only a pure literal paragraph parse, never a source verdict.

        A changed block address, owner, scope, text or declared period context
        invalidates the observation. No XML nodes or primary identities enter
        this reviewer-local cache; all returned containers are isolated.
        """
        from collections import OrderedDict
        key=(text,block,owner,current_scope,repr(baseline_periods))
        cache=getattr(self,'_prose_observation_cache',None)
        if cache is None:cache=OrderedDict();self._prose_observation_cache=cache
        if key in cache:
            cache.move_to_end(key)
            return copy.deepcopy(cache[key])
        records=_prose_observations(text,block,owner,current_scope,baseline_periods)
        cache[key]=copy.deepcopy(records)
        while len(cache)>4096:cache.popitem(last=False)
        return copy.deepcopy(cache[key])

    def observations(self,root,*,baseline_periods=(),include_empty=False,original_units=None):
        """Reuse a bounded private parse of EXACT XML and all scan context.

        Source selection and verdicts are deliberately recomputed. Returned
        records have no XML nodes and are deeply isolated from both callers
        and the parser's original result. The cache belongs to one reviewer.
        """
        from collections import OrderedDict
        key=(E.tostring(root),self.issuer,repr(baseline_periods),include_empty,repr(original_units))
        cache=getattr(self,'_observation_cache',None)
        if cache is None:cache=OrderedDict();self._observation_cache=cache
        if key in cache:
            cache.move_to_end(key)
            return copy.deepcopy(cache[key])
        records=scan(root,self.issuer,target=True,baseline_periods=baseline_periods,
                     include_empty=include_empty,original_units=original_units,prose_observer=self.prose_observations)
        cache[key]=copy.deepcopy(records)
        while len(cache)>2:cache.popitem(last=False)
        return copy.deepcopy(cache[key])

    def certify(self,root):
        return [{**record,'review':self.verdict(record)} for record in self.observations(root,baseline_periods=self.baseline_periods,include_empty=True,original_units=self.original_units)]

    def population_check(self,records,blocks):
        target=defaultdict(set)
        for r in records:
            k=r['key']
            if r['block'] in blocks and k and k[4]=='note':target[(r['block'],(*k[:3],*k[4:7],*k[8:]))].add((k[3],k[7]))
        for (_,context),members in target.items():
            views=self.population_views.get(context,{})
            if not views or any(values!=members for values in views.values()):return False
        return True

    def caption_coverage(self,before,after,blocks,records):
        old=before.find(q('body'));new=after.find(q('body'));compared=0
        for bi in blocks:
            if new[bi].tag!=q('p') or bi+1>=len(new) or new[bi+1].tag!=q('tbl'):continue
            old_text=paragraph_text(old[bi]);new_text=paragraph_text(new[bi])
            old_dates=[d for d in periods(old_text) if not _event_date(old_text,d,self.issuer)]
            new_dates=[d for d in periods(new_text) if not _event_date(new_text,d,self.issuer)]
            if [(d.get('start'),d['end']) for d in old_dates]==[(d.get('start'),d['end']) for d in new_dates]:continue
            # A caption is structurally adjacent and contains no monetary
            # observations of its own; its coverage is proved by actual columns.
            if re.search(r'\d[\d,.，．]*\s*(?:亿元|万元|元|%|倍)',new_text):continue
            table_records=[r for r in records if r['block']==bi+1]
            if not table_records or any(self.verdict(r)!='independently_verified' for r in table_records):
                return False,'independent_caption_source_unconfirmed',compared
            header_dates=[d for row in _cells(new[bi+1])[:3] for _,_,value in row for d in periods(value) if not _event_date(value,d,self.issuer)]
            if not new_dates or any(d['end'] not in {h['end'] for h in header_dates} for d in new_dates):
                return False,'independent_caption_column_conflict',compared
            for date in new_dates:
                if date.get('start') and any(r['key'][6]=='flow' and r['key'][10]==date['end'] and
                    r['key'][9]!=date['start'] for r in table_records):
                    return False,'independent_caption_interval_conflict',compared
            compared+=len(table_records)
        return True,'independent_caption_verified',compared

    def check(self,before,after,blocks):
        if _event_claims(before,blocks,self.issuer)!=_event_claims(after,blocks,self.issuer):
            return False,'independent_event_date_changed',0
        old=self.observations(before,baseline_periods=self.baseline_periods,include_empty=True,original_units=self.original_units)
        new=self.observations(after,baseline_periods=self.baseline_periods,include_empty=True,original_units=self.original_units)
        old_body=before.find(q('body'));new_body=after.find(q('body'))
        structural={bi for bi in blocks if old_body[bi].tag==q('tbl') and new_body[bi].tag==q('tbl') and
                    len(old_body[bi].findall(q('tr')))!=len(new_body[bi].findall(q('tr')))}
        if structural and not self.population_check(new,structural):return False,'independent_member_population_unconfirmed',0
        # Opaque row identity is independent of its reported scalar. An
        # inserted original claim cannot consume an unchanged distinct peer;
        # every new claim still needs the same independent restoration proof.
        signature=lambda r:(r['key'],r['value'],r.get('period_claim') if r['key'] is None else None,r.get('period_binding_claim') if r['key'] is None else None,r.get('unit'),repr(r.get('derivation')),r.get('source_state'),repr(r.get('preservation_gap')) if r['key'] is None else None,repr(r.get('raw_original_row')) if r['key'] is None else None)
        unchanged=Counter(signature(r) for r in old if r['block'] in blocks)
        reviewed=0;retained=0;retention_views=[];row_retention_context=[]
        for r in new:
            if r['block'] not in blocks:continue
            token=signature(r)
            if unchanged[token]:unchanged[token]-=1;continue
            if r.get('source_state')=='blank' and r['key'] is None and not r.get('preservation_gap'):continue
            if r.get('source_state')=='blank' and r['kind']=='cell':
                cell=new_body[r['block']].findall(q('tr'))[r['row']].findall(q('tc'))[r['cell']]
                if cell.find(q('tcPr')+'/'+q('cellIns')) is not None:continue
            verdict=self.verdict(r)
            if verdict!='independently_verified':
                from .direct_financial_preservation import restored_record
                if r['kind']=='cell' and restored_record(r,before,after,self,(old,new),retention_views):retained+=1;continue
                from .direct_financial_rows import restored_record as restored_row_record
                if r['kind']=='cell' and restored_row_record(r,before,after,self,(old,new),retention_views,row_retention_context):retained+=1;continue
                return False,verdict,reviewed
            reviewed+=1
        from .direct_financial_display import preserves_display
        if preserves_display(old,new,blocks,self,before):return False,'independent_existing_display_reconciliation_preserved',reviewed
        if contradictions(new)-contradictions(old):return False,'independent_new_reconciliation_conflict',reviewed
        caption_ok,caption_reason,caption_count=self.caption_coverage(before,after,blocks,new)
        if not caption_ok:return False,caption_reason,reviewed
        reviewed+=caption_count
        if self.errors:return False,self.errors[0],reviewed
        if retained:return True,'independent_original_restored_pending',reviewed
        return (True,'independently_verified',reviewed) if reviewed else (False,'independent_changed_fact_unresolved',0)
