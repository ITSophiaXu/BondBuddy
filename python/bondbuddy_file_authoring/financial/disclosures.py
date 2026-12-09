"""Generation-time disclosure requirements, independent of model omissions."""
import copy,hashlib,re
from collections import defaultdict
from decimal import Decimal
from .primitives import account,compact,period_text,display,semantic_text,unit,family,q,paragraph_text,scope,PRIMARY_ACCOUNTS,decimal
from .parsing import fields,table_layout,numeric_columns
from .fact_identity import complete,identity_key,compatible,with_entity,note_perimeter
from .semantic_rules import DISCLOSURE_RULES as RULES,PERIOD_RULES
from .prose_locator import contexts
from .source_structure import source_location,width as table_width


def _token(identity):return hashlib.sha256(identity_key(identity).encode()).hexdigest()[:16]


def _simple(table):
    rows=table['rows'];width=sum(c['span'] for c in rows[0]) if rows else 0
    return bool(width>1 and all(len(row)==width and all(c['span']==1 and not c.get('vmerge') for c in row) for row in rows))



def _source_shape(layout,table,rows,ledger):
    """Prove all original body axes before projecting requested note columns.

    Other complete periods/bases are structural evidence only. They never
    supply a selected value. Every body cell except a stable label axis must
    have complete source provenance and one consistent physical column type.
    Local target templates keep the original strict simple-table gate.
    """
    if _simple(table):return True
    own=lambda r:r['source']==layout['file'] and r.get('table_context')==layout.get('sheet',str(table['block']))
    evidence=[r for r in ledger if own(r) and r['state'] in ('known','zero','blank','dash')]
    locations=defaultdict(list)
    for r in evidence:locations[r['location']].append(r)
    parts=[b for b in layout['blocks'] if b['kind']=='t' and
           any(source_location(layout,b,c) in locations for row in b['rows'] for c in row)]
    if not any(b is table for b in parts):return False
    def axis(record):
        ident=record['identity']
        return (*(ident[k] for k in ('entity','scope','account','perimeter','measure','start','end','dimension','unit')),tuple(ident['limits']))
    columns=defaultdict(set);labels=set()
    for part in parts:
        _,head=numeric_columns(part,default_scope=part.get('scope'),default_unit=part.get('unit'))
        body={**part,'rows':part['rows'][head:]}
        if not _simple(body) or table_width(part)!=table_width(table):return False
        for row in body['rows']:
            uncovered=[]
            for cell in row:
                records=locations.get(source_location(layout,part,cell),())
                if not records:uncovered.append(cell['col'])
                else:
                    opening=PERIOD_RULES['calendar_opening_point']
                    for header in (h for row in part['rows'][:head] for h in row if h['col']<=cell['col']<h['col']+h['span']):
                        text=semantic_text(header['text'],(table.get('_identity_issuer'),))
                        if re.fullmatch(PERIOD_RULES['explicit_prior_closing']['pattern'],compact(text)):continue
                        if any(term in text for term in opening['observation_terms']) and any(opening['observation_basis'] not in r['identity']['limits'] for r in records):return False
                    columns[cell['col']].update(axis(r) for r in records)
            if len(uncovered)!=1:return False
            labels.update(uncovered)
    if len(labels)!=1 or any(len(values)!=1 for values in columns.values()):return False
    physical={next(iter(values)) for values in columns.values()}
    if len(physical)!=len(columns):return False
    return all(axis(r) in physical for r in rows if own(r))


def _rule(name):return next((r for r in (RULES['income'],RULES['balance']) if name in r['accounts']),None)


def _template_order(table):
    if not _simple(table):return None
    cols,_=numeric_columns(table,default_scope=table.get('scope'),default_unit=table.get('unit'))
    label=set(range(len(table['rows'][0])))-set(cols)
    return [next(iter(label)),*sorted(cols)] if len(label)==1 and cols else None


def _pending(plan,name,sc,perimeter,reason):
    token=hashlib.sha256(repr((name,sc,perimeter,reason)).encode()).hexdigest()[:16]
    if any(p['id']=='disclosure-pending:'+token for p in plan['positions']):return
    plan['positions'].append({'id':'disclosure-pending:'+token,'kind':'unlocated','account':name,'scope':sc,
        'period':None,'expected':None,'action':'unresolved','reason':reason})


def _pending_candidates(plan,rows,reason):
    seen={p['id'] for p in plan['positions']}
    for row in rows:
        ident=row['identity'];token='disclosure-source-candidate:'+_token(ident)
        if token in seen:continue
        seen.add(token)
        plan['positions'].append({'id':token,'kind':'unlocated','account':ident['account'],
            'scope':ident['scope'],'period':ident['end'],'identity':copy.deepcopy(ident),
            'expected':None,'action':'unresolved','reason':reason})


def prepare(plan,baseline,layouts,data):
    original_ids={p['id'] for p in plan['positions']}
    original_cells=defaultdict(list)
    for p in plan['positions']:
        if p['kind']=='cell' and p.get('identity'):original_cells[(p.get('table'),identity_key(p['identity']))].append(p)
    issuer=plan.get('issuer_name');paths,groups=contexts(baseline['blocks']);tables={b['block']:b for b in baseline['blocks'] if b['kind']=='t'}
    details=data.get('target',{}).get('details') or {}
    desired={p['end'] for p in details.get('target_reporting_periods',[]) or [] if isinstance(p,dict) and p.get('end')}
    discussions={};discussion_blocks=defaultdict(set)
    for b in baseline['blocks']:
        if b['kind']!='p' or b.get('external') or not any(p[1]=='financial' for p in paths[b['block']]):continue
        text=semantic_text(b['text'],(issuer,))
        for name in (*RULES['income']['accounts'],*RULES['balance']['accounts']):
            rule=_rule(name)
            if name not in text or rule['requires_discussion_detail'] and not re.search(RULES['detail_pattern'],text):continue
            own=[p for p in plan['positions'] if p.get('block')==b['block'] and p['kind']=='prose' and p['account']==name and not p.get('other_entity') and (not desired or p.get('period') in desired)]
            if own:discussions.setdefault((name,own[0]['scope']),b);discussion_blocks[(name,own[0]['scope'])].add(b['block'])
    for spec in plan.get('tables',[]):
        table=tables.get(spec['baseline_block'])
        if not table or not any(p[1]=='financial' for p in paths.get(table['block'],())):continue
        for name in (*RULES['income']['accounts'],*RULES['balance']['accounts']):
            if name in semantic_text(table['title'],(issuer,)) and re.search(RULES['detail_pattern'],table['title']):
                # The existing detail table itself establishes applicability;
                # an additional prose balance citation is not required.
                discussions.setdefault((name,spec['scope']),table)
    uncovered=set()
    for p in list(plan['positions']):
        if p['kind']!='prose' or p.get('other_entity') or p['account'] not in PRIMARY_ACCOUNTS or _rule(p['account']):continue
        key=(p['account'],p['scope'])
        if key in uncovered or not any(x[1]=='financial' for x in paths.get(p['block'],())) or not re.search(RULES['detail_pattern'],p['text']):continue
        uncovered.add(key)
        plan['positions'].append({'id':'disclosure-policy-pending:'+hashlib.sha256(repr(key).encode()).hexdigest()[:16],
            'kind':'unlocated','account':p['account'],'scope':p['scope'],'period':p.get('period'),'expected':None,
            'action':'unresolved','reason':'disclosure_applicability_rule_uncovered'})
    records=defaultdict(list);header_records=defaultdict(list)
    numeric=defaultdict(list)
    for r in plan.get('source_facts',[]):numeric[(r['source'],r['location'])].append(r)
    for state in plan.get('source_value_states',[]):
        ident=state.get('identity',{})
        if not complete(ident) or ident['role']!='note' or ident['dimension']!='RMB':continue
        key=(ident['account'],ident['scope'],ident['perimeter'])
        if (key[0],key[1]) not in discussions:continue
        header_records[key].append(state)
        if ident['limits']:continue
        matches=numeric.get((state['source'],state['location']),[])
        row={**state,'value':matches[0]['value'] if matches else None,'numeric':copy.deepcopy(matches)}
        records[key].append(row)
    specs=[];wanted=set(desired)
    for (name,sc),anchor in discussions.items():
        if re.search(RULES['detail_pattern'],anchor.get('text',anchor.get('title',''))) and not any(k[:2]==(name,sc) for k in records):
            plan['positions'].append({'id':'disclosure-source-missing:'+hashlib.sha256((name+sc).encode()).hexdigest()[:16],
                'kind':'unlocated','account':name,'scope':sc,'period':max(wanted) if wanted else None,'expected':None,
                'action':'unresolved','reason':'disclosure_note_source_missing'})
    for (name,sc,perimeter),rows in sorted(records.items()):
        rows=[r for r in rows if not wanted or r['identity']['end'] in wanted]
        if not rows:
            _pending(plan,name,sc,perimeter,'disclosure_current_period_note_missing');continue
        if not any(r['identity']['level']=='table_total' for r in rows):
            _pending(plan,name,sc,perimeter,'disclosure_note_total_or_scope_unconfirmed')
            _pending_candidates(plan,rows,'disclosure_note_total_or_scope_unconfirmed');continue
        anchor=discussions[(name,sc)];safe=True;reason=None;by_identity=defaultdict(list)
        populations=defaultdict(lambda:defaultdict(set))
        for r in rows:
            ident=r['identity'];column=(ident['end'],ident.get('start'),ident['measure'])
            populations[column][(r['source'],r.get('table_context'))].add((identity_key(ident),Decimal(r['value']) if r['value'] is not None else None,r['state']))
        if any(len({frozenset(values) for values in views.values()})>1 for views in populations.values()):safe=False;reason='disclosure_source_populations_differ'
        for r in rows:by_identity[identity_key(r['identity'])].append(r)
        unique=[]
        for rs in by_identity.values():
            r=rs[0];ident=r['identity'];states={x['state'] for x in rs};values={Decimal(x['value']) if x['value'] is not None else None for x in rs}
            if states-{'known','zero','blank','dash'} or len(states)>1 or len(values)>1:
                safe=False;reason='disclosure_source_conflict_or_unparsed'
            if len(ident['members'])!=1 or ident['level'] not in ('member','table_total'):
                safe=False;reason='disclosure_member_hierarchy_requires_review'
            unique.append(r)
        # A note's exact perimeter supplies its own caption, never a whole-account total alias.
        captions=[b for l in layouts if l.get('financial') for b in l['blocks'] if b['kind']=='t' and
                  note_perimeter(b['title'],issuer)==perimeter and scope(semantic_text(b['title'],(issuer,))) in (None,sc) and
                  any(r['source']==l['file'] and r.get('table_context')==l.get('sheet',str(b['block'])) for r in rows) and
                  _source_shape(l,b,rows,header_records[(name,sc,perimeter)])]
        if not captions:
            _pending(plan,name,sc,perimeter,'disclosure_source_table_structure_requires_review')
            _pending_candidates(plan,rows,'disclosure_source_table_structure_requires_review');continue
        caption=captions[0]['title'];source_unit=unique[0]['identity']['unit']
        note_type=next((kind for kind,rule in RULES['note_types'].items() if re.search(rule['pattern'],caption)),None)
        if note_type not in _rule(name)['note_types']:safe=False;reason='disclosure_note_type_rule_uncovered'
        if any(r['identity']['unit']!=source_unit for r in unique):safe=False;reason='disclosure_source_unit_conflict'
        columns=sorted({(r['identity']['end'],r['identity'].get('start'),r['identity']['measure']) for r in unique},key=lambda x:(x[0],x[1] or '',x[2]),reverse=True)
        if _simple(captions[0]) and table_width(captions[0])!=len(columns)+1:safe=False;reason='disclosure_source_columns_require_review'
        members=[]
        for r in sorted(unique,key=lambda r:(r['identity']['level']=='table_total',r['location'])):
            member=tuple(r['identity']['members'])
            if member not in members:members.append(member)
        raw_rows=[['项目',*(period_text(end,bool(start),start)+' '+RULES['measure_labels'].get(measure,measure) for end,start,measure in columns)]]
        cells={}
        for member in members:
            values=[member[-1] if member else name]
            for col in columns:
                matches=[r for r in unique if tuple(r['identity']['members'])==member and (r['identity']['end'],r['identity'].get('start'),r['identity']['measure'])==col]
                r=matches[0] if len(matches)==1 else None
                if r is None:safe=False;reason='disclosure_incomplete_member_period_grid';values.append('');continue
                literal=('' if r['state']=='blank' else '—' if r['state']=='dash' else display(r['value'],source_unit,r['identity']['precision'])) if r['value'] is not None or r['state'] in ('blank','dash') else ''
                cells[(len(raw_rows),len(values))]=r;values.append(literal)
            raw_rows.append(values)
        blueprint={'kind':'t','block':-1,'title':caption,'context':caption,'family':family(caption),'scope':sc,'unit':source_unit,
            '_identity_issuer':issuer,'rows':[[{'row':ri,'cell':ci,'col':ci,'span':1,'vmerge':None,'text':v} for ci,v in enumerate(row)] for ri,row in enumerate(raw_rows)]}
        parsed=fields(blueprint,default_scope=sc,default_unit=source_unit)
        parsed_by_cell={(f['row'],f['cell']):f for f in parsed}
        for cell,r in cells.items():
            f=parsed_by_cell.get(cell)
            if not f or not compatible(r['identity'],with_entity(f['identity'],issuer)):
                safe=False;reason='disclosure_blueprint_identity_unconfirmed'
        old_specs=[s for s in plan['tables'] if s['baseline_block'] in tables and s['scope']==sc and
                   note_perimeter(tables[s['baseline_block']]['title'],issuer)==perimeter]
        existing=old_specs[0] if len(old_specs)==1 else None
        if len(old_specs)>1:safe=False;reason='disclosure_existing_table_ambiguous'
        if not existing and len(discussion_blocks[(name,sc)])!=1:safe=False;reason='disclosure_discussion_anchor_ambiguous'
        if existing and not _simple(tables[existing['baseline_block']]):safe=False;reason='disclosure_existing_complex_table'
        if existing:
            known_measures={p.get('identity',{}).get('measure') for p in plan['positions'] if p['kind']=='cell' and
                            p.get('table')==existing['id'] and complete(p.get('identity',{}))}
            if not {column[2] for column in columns}<=known_measures:safe=False;reason='disclosure_existing_measure_requires_review'
        template=next((t for t in groups[paths[anchor['block']]] if t['kind']=='t' and _template_order(t) and
                       len(t['rows'][0])==len(raw_rows[0])),None)
        if not existing and template is None:safe=False;reason='disclosure_same_section_template_missing'
        tid=existing['id'] if existing else len(plan['tables'])
        if not existing:
            plan['tables'].append({'id':tid,'family':blueprint['family'],'title':caption,'baseline_block':-1,'baseline_periods':[],
                'periods':sorted({x[0] for x in columns},reverse=True),'starts':{x[0]:x[1] for x in columns},'scope':sc,'unit':source_unit,
                'labels':sorted({f['account'] for f in parsed}),'new_disclosure':True,'perimeter':perimeter})
        spec={'id':f'disclosure:{tid}:{_token(unique[0]["identity"])}','table':tid,'account':name,'scope':sc,
            'perimeter':perimeter,
            **({'source_header_rule_version':RULES['source_header_normalization']['version']} if not _simple(captions[0]) else {}),
            'caption':caption if unit(caption) else caption+' 单位：'+source_unit,'anchor':anchor['block'],
                'template':template['block'] if template else None,'rows':raw_rows,'safe':safe,'reason':reason,'new_table':not existing}
        specs.append(spec)
        if existing and not safe:_pending(plan,name,sc,perimeter,reason)
        if not existing:
            plan['positions'].append({'id':spec['id'],'kind':'unlocated','account':name,'scope':sc,'period':None,'expected':None,
                'action':'insert','table':tid,'disclosure_requirement':spec['id'],'reason':reason})
        for cell,r in cells.items():
            ident=r['identity'];f=parsed_by_cell.get(cell,{})
            old=[p for p in original_cells.get((tid,identity_key(ident)),[]) if compatible(p['identity'],ident)]
            if old:
                if safe:
                    for p in old:p.update(disclosure=spec['id'],required_state=r['state'] if r['state'] in ('blank','dash') else None,
                        expected_literal=raw_rows[cell[0]][cell[1]],expected=r['value'],action='update',reason=None)
                continue
            if existing and not safe:
                # The raw candidate stays frozen, but ambiguous membership is
                # not asserted to be a cell of an already identified table.
                plan['positions'].append({'id':'disclosure-candidate:'+_token(ident)+':'+str(tid),
                    'kind':'unlocated','account':f.get('account') or name,'scope':sc,'period':ident['end'],
                    'identity':copy.deepcopy(ident),'expected':None,'action':'unresolved','reason':reason,
                    'disclosure_candidate':spec['id']})
                continue
            target_unit=ident['unit'];target_precision=ident['precision']
            if existing:
                formats=[p for p in plan['positions'] if p['kind']=='cell' and p.get('table')==tid and p.get('period')==ident['end'] and
                    p.get('identity',{}).get('measure')==ident['measure'] and p.get('unit') in ('元','万元','亿元')]
                units={p['unit'] for p in formats};precisions={p['precision'] for p in formats}
                if len(units)>1:
                    _pending(plan,name,sc,perimeter,'disclosure_existing_display_unit_ambiguous');continue
                target_unit=next(iter(units)) if units else existing['unit']
                if len(precisions)==1:target_precision=next(iter(precisions))
                if target_unit not in ('元','万元','亿元'):
                    _pending(plan,name,sc,perimeter,'disclosure_existing_display_unit_unconfirmed');continue
            target_identity={**copy.deepcopy(ident),'unit':target_unit,'precision':target_precision}
            plan['positions'].append({'id':'disclosure-cell:'+_token(ident)+':'+str(tid),'kind':'cell','table':tid,
                'account':f.get('account') or ident['account']+'/'+str(ident['members'][-1] if ident['members'] else ident['account']), 'label':raw_rows[cell[0]][0],
                'scope':sc,'period':ident['end'],'start':ident.get('start'),'unit':target_unit,'precision':target_precision,
                'identity':target_identity,'expected':r['value'] if safe else None,'action':'insert' if safe else 'unresolved',
                'old':None,'source':r['numeric'][0] if r['numeric'] else {'source':r['source'],'location':r['location'],'state':r['state']},
                'disclosure':spec['id'],'required_state':r['state'] if r['state'] in ('blank','dash') else None,
                'expected_literal':raw_rows[cell[0]][cell[1]],'reason':reason})
    plan['disclosures']=specs;plan['disclosure_rules_version']=RULES['version']
    plan['disclosure_inventory']={'added_position_ids':sorted(p['id'] for p in plan['positions'] if p['id'] not in original_ids)}
    return plan


def audit_disclosures(plan,blocks,items,matched,field_cache):
    specs={s['id']:s for s in plan.get('disclosures',[])};issuer=plan.get('issuer_name')
    for p in items:
        spec=specs.get(p.get('disclosure') or p.get('disclosure_requirement'))
        if not spec:continue
        table=matched.get(spec['table'])
        if p.get('disclosure_requirement'):
            p.update(verdict='correct' if table else 'missing',target={'block':table['block']} if table else None,reason=None if table else spec.get('reason') or 'applicable_disclosure_table_missing')
        elif not spec['safe']:p.update(verdict='unresolved',target=None,reason=spec.get('reason'))
        elif not table:p.update(verdict='missing',target=None,reason=spec.get('reason') or 'applicable_disclosure_table_missing')
        else:
            fs=[f for f in field_cache.get(spec['table'],[]) if compatible(p['identity'],with_entity(f.get('identity',{}),issuer))]
            if len(fs)==1:
                f=fs[0];literal=f['text'];good=(literal.strip()=='' if p.get('required_state')=='blank' else bool(re.fullmatch(r'[-—–－]+',literal.strip())) if p.get('required_state')=='dash' else f.get('value') is not None and p.get('expected') is not None and decimal(literal)==decimal(display(p['expected'],f['unit'],p['precision'])))
                p.update(verdict='correct' if good else 'wrong',target={'block':table['block'],'row':f['row'],'cell':f['cell'],'text':literal},reason=None if good else 'applicable_disclosure_value_mismatch')
            else:p.update(verdict='missing' if not fs else 'unresolved',target={'block':table['block'],'insert':True} if not fs else None,reason='applicable_disclosure_member_missing' if not fs else 'applicable_disclosure_member_ambiguous')
    return items


def insert_tables(root,plan,report,patcher,author):
    """Append tracked table blocks only after a uniquely located discussion."""
    from lxml import etree as E
    from .parsing import layout_document
    body=root.find(q('body'));blocks=layout_document(body);paths,groups=contexts(blocks);insertions=[];ids=[]
    source_nodes={b['block']:body[b['block']] for b in blocks if b['kind']=='t'};original_nodes=list(body)
    present={p.get('table') for p in report['positions'] if p.get('disclosure_requirement') and p['verdict']=='correct'}
    # Insert from the end so all pre-existing block indices remain stable while
    # preparing the candidate; transactions subsequently remap committed IDs.
    requests=[]
    for spec in plan.get('disclosures',[]):
        if not spec['new_table'] or not spec['safe'] or spec['table'] in present:continue
        anchors={p['target']['block'] for p in report['positions'] if p['kind']=='prose' and p['account']==spec['account'] and
                 p['scope']==spec['scope'] and p.get('target') and p['target'].get('span')}
        if len(anchors)!=1:continue
        anchor=next(iter(anchors));path=paths.get(anchor)
        if any(b['kind']=='t' and note_perimeter(b['title'],plan.get('issuer_name'))==spec['perimeter'] for b in groups.get(path,[])):continue
        template=next((b for b in groups.get(path,[]) if b['kind']=='t' and _template_order(b) and len(b['rows'][0])==len(spec['rows'][0])),None)
        if template is None:continue
        requests.append((anchor,spec,template))
    for anchor,spec,template in sorted(requests,key=lambda x:x[0],reverse=True):
        source=copy.deepcopy(source_nodes[template['block']]);order=_template_order(template)
        for row in source.findall(q('tr')):
            cells=row.findall(q('tc'))
            for cell in cells:row.remove(cell)
            for i in order:row.append(cells[i])
        grid=source.find(q('tblGrid'))
        if grid is None or len(grid.findall(q('gridCol')))!=len(order):continue
        columns=grid.findall(q('gridCol'))
        for col in columns:grid.remove(col)
        for i in order:grid.append(columns[i])
        table=copy.deepcopy(source);old_rows=source.findall(q('tr'))
        for n in list(table.iter()):
            if n.tag in {q('tblPrChange'),q('tblGridChange')} and n.getparent() is not None:n.getparent().remove(n)
        if len(old_rows)<2:continue
        for n in list(table):
            if n.tag==q('tr'):table.remove(n)
        def marker(props):
            E.SubElement(props,q('ins'),{q('author'):author,q('id'):str(patcher.next_id),q('date'):patcher.date});patcher.next_id+=1
        for ri,values in enumerate(spec['rows']):
            row=copy.deepcopy(old_rows[0 if ri==0 else 1]);props=row.find(q('trPr'))
            if props is None:props=E.Element(q('trPr'));row.insert(0,props)
            for n in list(props):
                if n.tag in {q('ins'),q('del'),q('trPrChange')}:props.remove(n)
            marker(props)
            for cell,text in zip(row.findall(q('tc')),values):
                proto=cell.find(q('p'));pp=copy.deepcopy(proto.find(q('pPr'))) if proto is not None and proto.find(q('pPr')) is not None else None
                rp=copy.deepcopy(proto.find('.//'+q('rPr'))) if proto is not None and proto.find('.//'+q('rPr')) is not None else None
                cp=cell.find(q('tcPr'))
                if cp is not None:
                    for n in list(cp):
                        if n.tag in {q('cellIns'),q('cellDel'),q('tcPrChange')}:cp.remove(n)
                for n in list(cell):
                    if n.tag!=q('tcPr'):cell.remove(n)
                paragraph=E.SubElement(cell,q('p'))
                if pp is not None:
                    for n in list(pp.iter()):
                        if n.tag in {q('ins'),q('del'),q('pPrChange')} and n.getparent() is not None:n.getparent().remove(n)
                    paragraph.append(pp)
                if rp is not None:
                    for n in list(rp):
                        if n.tag in {q('ins'),q('del'),q('rPrChange')}:rp.remove(n)
                    run=E.SubElement(paragraph,q('r'));run.append(rp);E.SubElement(run,q('t')).text=''
                patcher.replace(paragraph,0,0,text)
            table.append(row)
        caption=E.Element(q('p'));reference=original_nodes[template['block']-1] if template['block'] and original_nodes[template['block']-1].tag==q('p') else None
        pp=reference.find(q('pPr')) if reference is not None else None
        props=E.SubElement(caption,q('pPr'))
        if pp is not None:
            for child in pp:
                if child.tag in {q('pStyle'),q('spacing'),q('jc'),q('ind'),q('keepNext'),q('keepLines')}:props.append(copy.deepcopy(child))
        rp=E.SubElement(props,q('rPr'));marker(rp)
        font=reference.find('.//'+q('rPr')) if reference is not None else None
        if font is not None:
            run=E.SubElement(caption,q('r'));style=copy.deepcopy(font)
            for child in list(style):
                if child.tag in {q('ins'),q('del'),q('rPrChange')}:style.remove(child)
            run.append(style);E.SubElement(run,q('t')).text=''
        patcher.replace(caption,0,0,spec['caption'])
        body.insert(anchor+1,caption);body.insert(anchor+2,table)
        insertions.append({'after':anchor,'nodes':[caption,table],'disclosure':spec['id']})
        ids.extend(p['id'] for p in plan['positions'] if p.get('disclosure')==spec['id'] or p.get('disclosure_requirement')==spec['id'])
    # Element handles are internal to this candidate and never serialized.
    return insertions,ids
