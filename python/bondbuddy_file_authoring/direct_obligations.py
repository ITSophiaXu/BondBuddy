"""Prepare and independently check physical disclosure obligations for one locked same-issuer job."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import direct_investment_cash_outflow as investment_outflow
from . import direct_closed_statement_details as closed_details
from .direct_source_facts import (
    DATE, HEADERS, PRIMARY, TOTALS, UNIT, UNIT_SCALE, amount, checked_path, compact,
    component_labels, continues_table, headers, index_sources, label_key, measure_sections, metadata, periods,
    scopes, topic_of, word_content,ratio_basis,
)

OUT = Path('scratch/financial-obligations')
PRIMARY_TOPICS = set(PRIMARY.values())
PLACEHOLDER = re.compile('待(?:核实|确认|补充|核对|填写)|未提供|尚待|详见原稿|待定')


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_symlink():
        raise ValueError('financial_result_path_unsafe')
    with NamedTemporaryFile('w',encoding='utf-8',dir=path.parent,delete=False) as tmp:
        json.dump(data,tmp,ensure_ascii=False,separators=(',',':'))
    Path(tmp.name).replace(path)


def term_match(text,key):
    return len(key)>=2 and key not in TOTALS and key in compact(text)


def shown(fact,unit,sample):
    if unit not in UNIT_SCALE or fact['unit'] not in UNIT_SCALE:
        return None
    sample=compact(sample)
    places = len(sample.split('.')[-1]) if '.' in sample else 0
    places = places if amount(sample) is not None else 2
    value = Decimal(fact['value'])*UNIT_SCALE[fact['unit']]/UNIT_SCALE[unit]
    rounded = value.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
    if rounded==0:
        rounded=abs(rounded)
    formatted = format(rounded, (',' if ',' in sample or '，' in sample else '') + f'.{places}f')
    return '('+formatted[1:]+')' if rounded<0 and sample.startswith('(') else formatted


def reporting_pairs(data,source):
    """Map only complete, declared windows with a common issuer scope and period type."""
    old=data.get('source_reporting_periods') or source.get('reporting_periods') or []
    new=(data.get('target',{}).get('details') or {}).get('target_reporting_periods') or []
    pairs={}
    targets=defaultdict(set)
    for scope in ('consolidated','parent'):
        def ends(rows):
            # The requested dates describe the intended window. An omitted UI scope
            # neither proves nor contradicts a scope printed on an actual statement.
            return sorted({p['end'] for p in rows if p.get('scope') in (None,scope)
                           and re.fullmatch(r'\d{4}-\d\d-\d\d',str(p.get('end') or ''))},reverse=True)
        originals,requested=ends(old),ends(new)
        targets[scope].update(requested)
        if not originals or not requested:
            continue
        if len(originals)==len(requested):
            pairs.update({(scope,a):b for a,b in zip(originals,requested)})
        else:
            for common in set(originals)&set(requested):
                pairs[scope,common]=common
            missing=[p for p in requested if p not in originals]
            remaining=[p for p in originals if p not in requested]
            if len(missing)==len(remaining)==1:
                pairs[scope,remaining[0]]=missing[0]
    return pairs,targets


def relabel(text,old,new,kind):
    """Render the new date in the old heading's style; preserve unrelated wording."""
    def replace(match):
        parsed=periods(match[0])
        if not parsed or parsed[0][0]!=old:
            return match[0]
        end=date.fromisoformat(new)
        token=match[0]
        if '-' in token and '年' not in token:
            return new
        if '月' in token and '日' in token:
            return f'{end.year}年{end.month}月{end.day}日'
        if kind=='flow':
            return f'{end.year}年度' if end.month==12 else f'{end.year}年1-{end.month}月'
        return f'{end.year}年末' if end.month==12 else f'{end.year}年{end.month}月末'
    return DATE.sub(replace,text)


def applicable_knowledge(root,data):
    result=[]
    for item in data.get('knowledge',[]):
        rel=item['local_path']
        path=checked_path(root,rel,item.get('sha256'))
        for i,line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(),1):
            if line.strip():
                result.append({'source':f'{rel}#text/{i}-{i}','text':line.strip()})
    return result


class Facts:
    def __init__(self,facts,issuer,printed_empty=()):
        self.by_key=defaultdict(list)
        self.by_topic=defaultdict(list)
        self.by_source={f['source']:f for f in facts}
        self.percentages=defaultdict(list)
        self.section_headings=defaultdict(set)
        self.empty=defaultdict(list)
        for cell in printed_empty:
            if cell['issuer']==issuer and cell['scope'] and cell['unit']:
                self.empty[cell['key'],cell['topic'],cell['scope'],cell['period'],cell['period_kind']].append(cell['source'])
        self.issuer=issuer
        for fact in facts:
            if fact.get('measure')=='ratio':
                self.percentages[fact['key'],fact['topic'],fact['scope'],fact['period'],fact['period_kind'],fact['ratio_basis']].append(fact)
                continue
            self.by_key[fact['key']].append(fact)
            self.by_topic[fact['topic']].append(fact)
            if fact.get('axis') and self.bound(fact,fact['scope'],fact['period'],fact['period_kind']):
                index=(fact['key'],fact['topic'],fact['scope'],fact['period'],fact['period_kind'])
                self.section_headings[index].add(fact['axis_source'])
        keys=sorted((k for k in self.by_key if len(k)>=2 and k not in TOTALS),key=len,reverse=True)
        self.mentions=re.compile('|'.join(map(re.escape,keys))) if keys else None

    def bound(self,fact,scope,period,kind):
        return (scope is not None and fact['scope']==scope and fact['issuer']==self.issuer
                and fact['period']==period and fact['period_kind']==kind and fact['unit'] in UNIT_SCALE
                and fact['unique_column'])

    def lookup(self,key,topic,scope,period,kind,axis=None):
        if not axis and (key,topic,scope,period,kind) in self.section_headings:
            return []
        candidates=[f for f in self.by_key[key] if self.bound(f,scope,period,kind) and f.get('axis')==axis]
        specific=[f for f in candidates if f['topic']==topic and topic]
        if specific or axis:
            return specific
        terms=('账龄','款项性质','坏账准备','减值准备','受限','受限制','融资租赁','种类','分类','账面余额','账面价值')
        detailed=[f for f in candidates if f['topic'] and f['topic'] not in PRIMARY_TOPICS
                  and f['topic'] in topic and all(w not in topic or w in f['topic']+f['subtopic'] for w in terms)]
        if detailed:
            return detailed
        return []

    def ratio(self,key,topic,scope,period,kind,basis,axis=None):
        if not (topic and scope and basis):
            return []
        return [f for f in self.percentages.get((key,topic,scope,period,kind,basis),[])
                if f['issuer']==self.issuer and f['unique_column'] and f.get('axis')==axis]


def unique(facts):
    return bool(facts) and len({Decimal(f['value'])*UNIT_SCALE[f['unit']] for f in facts})==1


def schedule_title(caption):
    title=re.sub(r'^最近[一二两三四五六七八九十\d]+年(?:(?:及|又|和)?[一二两三四五六七八九十\d]+期)?末?', '', topic_of(caption))
    return re.sub(r'(?:分类列示|分类披露|明细列示|明细|情况|分类|构成)$','',title)


def schedule_topic_matches(fact,title):
    return not title or not fact.get('subtopic') or title==schedule_title(fact['subtopic'])


def matched_schedule_total(candidates, members, title):
    if not members or not candidates or any(not f.get('component_labels') for f in candidates):
        return []
    target=set(members)
    matching=[]
    for f in candidates:
        source=set(f['component_labels'])
        if schedule_topic_matches(f,title) and (source==target or (source<target and title and f.get('subtopic_source'))):
            matching.append(f)
        elif source & target:
            return []
    if not unique(matching) or any(not f.get('component_sources') for f in matching):
        return []
    return matching


def percentage(dividend,divisor,sample):
    old=compact(sample)
    if not divisor or amount(old.rstrip('%')) is None:
        return None
    places=len(old.rstrip('%').split('.')[-1]) if '.' in old else 0
    result=(dividend*100/divisor).quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
    return f'{result:.{places}f}'+('％' if '％' in sample else '%' if '%' in old else '')


def ratio_denominator(rows,first,rc,ac):
    """Prove the old displayed denominator against multiple rows before applying the same basis."""
    denominators=[]
    for total in rows[first:]:
        if not total or len(total)<=max(rc,ac) or not re.search('(?:合计|总计)$',label_key(total[0])):
            continue
        old_den=amount(total[ac])
        if not old_den:
            continue
        sample_pairs=[(amount(row[ac]),row[rc]) for row in rows[first:] if len(row)>max(ac,rc)
                      and amount(row[ac]) not in (None,0,old_den) and amount(compact(row[rc]).rstrip('%')) is not None]
        if (sample_pairs and all(percentage(a,old_den,s)==s.strip() for a,s in sample_pairs)
                and percentage(old_den,old_den,total[rc])==total[rc].strip()):
            denominators.append(label_key(total[0]))
    return denominators[0] if len(denominators)==1 else None


def ratio_proof(rows,rc,r,denominator_key,facts,context):
    if not denominator_key:
        return None
    fetch=lambda k:facts.lookup(k,context['topic'],context['scope'],context['period'],context['period_kind'])
    numerator=fetch(label_key(rows[r][0]))
    denominator=fetch(denominator_key)
    if not unique(numerator) or not unique(denominator):
        return None
    yuan=lambda f:Decimal(f['value'])*UNIT_SCALE[f['unit']]
    sample=rows[r][rc]
    if (yuan(numerator[0])==0 and yuan(denominator[0])>0 and compact(sample) in ('','-','—','–','－')):
        styles={re.sub(r'\d+','0',compact(row[rc])) if '.' not in compact(row[rc]) else
                '0.'+'0'*len(compact(row[rc]).rstrip('%').split('.')[-1])+('%' if '%' in compact(row[rc]) else '')
                for row in rows if len(row)>rc and amount(compact(row[rc]).rstrip('%')) not in (None,0,100)}
        if len(styles)==1:
            sample=styles.pop()
    new=percentage(yuan(numerator[0]),yuan(denominator[0]),sample)
    return (new,[*numerator,*denominator]) if new is not None else None


class Builder:
    def __init__(self,data,facts,knowledge,pairs,targets):
        self.data,self.facts,self.knowledge,self.pairs,self.targets=data,facts,knowledge,pairs,targets
        self.obligations,self.groups,self.operations=[],[],[]
        self.limits=[]
        self.historical=defaultdict(list)
        self.statement_history=defaultdict(list)
        self.document_scope=None
        self.last_section=None

    def index_historical(self,table,context):
        meta=metadata(context,self.facts.issuer)
        topic=meta['topic']
        if topic not in PRIMARY_TOPICS or not meta['scope'] or not meta['unit']:
            return
        layout=headers(table['rows'],meta)
        if not layout:
            return
        _,first,cols,ratios=layout
        for r,row in enumerate(table['rows'][first:],first):
            if not row:
                continue
            k=label_key(row[0])
            if k in TOTALS:
                continue
            for c,(end,kind) in cols.items():
                if c>=len(row) or c in ratios or amount(row[c]) is None:
                    continue
                coord=table['coords'][r][c]
                if coord is None:
                    continue
                self.statement_history[k].append(dict(source=f'{self.data["baseline_path"]}#docx/t/{table["index"]}/{r}/{coord}',
                    period=end,period_kind=kind,scope=meta['scope'],topic=topic,issuer=self.facts.issuer,
                    value=str(amount(row[c])),unit=meta['unit'],unique_column=True))

    def add(self,status,kind,loc,old,reason,refs=(),facts=(),rules=(),new=None,op='replace',extra=None,
            allowed=None,checks=None):
        refs=list(dict.fromkeys([*refs,*(f['source'] for f in facts),
                                 *(f[k] for f in facts for k in ('axis_source','column_source') if f.get(k)),
                                 *(operand for f in facts for operand in f.get('operands',[])),*(k['source'] for k in rules)]))
        ident='ob-'+hashlib.sha256(json.dumps([kind,loc,reason,(extra or {}).get('row_label')],ensure_ascii=False).encode()).hexdigest()[:20]
        obligation=dict(id=ident,status=status,kind=kind,location=loc,old=old,evidence=refs,reason=reason)
        if new is not None:
            obligation['expected']=new
        if checks:
            obligation.update(checks)
        if extra:
            obligation.update(extra)
        self.obligations.append(obligation)
        if status=='ready':
            operation=dict(kind=op,location=loc,old=old,new=new,obligation_id=ident,evidence=refs)
            if op=='insert_row':
                operation.update(cells=extra['cells'],host_authorized=True)
            self.operations.append(operation)
        elif status=='review' and not obligation.get('retain_verified'):
            actions=allowed or ['replace','unresolved']
            self.groups.append({**obligation,'allowed_actions':actions,'facts':list(facts),'knowledge':list(rules)})

    def rules(self,keys):
        return [rule for rule in self.knowledge if any(term_match(rule['text'],k) for k in keys)]

    def close_source_gaps(self):
        """Only the host can classify an unbacked row in a column that already has proved new facts."""
        items={i['id']:i for i in self.obligations}
        remaining=[]
        for g in self.groups:
            if g['kind']!='table_cell' or not g.get('gap_permitted'):
                remaining.append(g)
                continue
            relevant=[f for f in g['facts'] if
                      self.facts.bound(f,g['scope'],g['period'],g['period_kind']) and
                      f['topic']==g['topic'] and f.get('axis')==g.get('axis')]
            if relevant and not g.get('ratio'):
                # Contradictory sources require a judgment; the author cannot present
                # one of two different figures as a verified amount.
                remaining.append(g)
                continue
            original=g['old']
            # Preserve even a printed dash, and name an empty cell explicitly.
            new=f'本期未核实（原{g["old_period"]}列示{original if original else "空白"}）'
            item=items[g['id']]
            item.update(status='ready',expected=new,disclosed_gap=True)
            self.operations.append(dict(kind='replace',location=g['location'],old=original,new=new,host_authorized=True,
                field_binding=dict(kind='historical_gap',old=original,new=new,period=g['old_period']),
                obligation_id=g['id'],evidence=g['evidence']))
            self.limits.append(dict(location=g['location'],reason='new_period_cell_disclosed_as_unverified',
                                    obligation_id=g['id'],evidence=g['evidence']))
        self.groups=remaining

    def table(self,block,context,continued=False):
        carried=self.last_section if continued else None
        self.last_section=None
        rows=block['rows']
        if not rows:
            return
        meta=metadata(context,self.facts.issuer)
        layout=headers(rows,meta)
        if not layout:
            return
        h,first,cols,ratios=layout
        scope,unit,topic=meta['scope'],meta['unit'],meta['topic']
        caption=next((v for v in reversed(context) if v and not UNIT.search(v)), '')
        members=component_labels(rows,first) if topic not in PRIMARY_TOPICS else []
        named_detail=bool(re.search(r'(?:明细|分类|构成)(?:表|情况|列示|披露)?$',compact(caption)))
        title=schedule_title(caption) if members or named_detail and topic not in PRIMARY_TOPICS else ''
        keys=[label_key(r[0]) for r in rows[first:] if r]
        scope_evidence=[]
        different_issuer=meta['issuer'] not in (None,self.facts.issuer)
        if not scope and self.document_scope and not different_issuer and not re.search('母公司|子公司|担保人|其他主体',caption):
            scope=self.document_scope['scope']
            scope_evidence.append(self.document_scope['source'])
        # A source statement can identify an unlabeled analysis schedule only through
        # independent historical amounts in that schedule, at the same displayed precision.
        if unit and not different_issuer and not re.search('子公司|担保人|其他主体',caption) and (not scope or topic not in self.facts.by_topic):
            matches=defaultdict(set)
            match_refs=defaultdict(set)
            for row in rows[first:]:
                if not row:
                    continue
                k=label_key(row[0])
                if k in TOTALS:
                    continue
                for c,(old_end,kind) in cols.items():
                    if c>=len(row) or c in ratios or amount(row[c]) in (None,0):
                        continue
                    history=() if re.search('有息|带息|受限|担保|质押',topic) else self.statement_history[k]
                    for f in [*self.facts.by_key[k],*history]:
                        if (schedule_topic_matches(f,title) and self.facts.bound(f,f['scope'],old_end,kind) and (not scope or f['scope']==scope)
                                and (not topic or topic not in self.facts.by_topic or topic==f['topic'])
                                and amount(shown(f,unit,row[c]))==amount(row[c])):
                            matches[f['scope'],f['topic']].add(k)
                            match_refs[f['scope'],f['topic']].add(f['source'])
            compatible=[s for s,ks in matches.items() if len(ks)>=2]
            if len(compatible)==1:
                scope,topic=compatible[0]
                scope_evidence=sorted(match_refs[compatible[0]])
        local=lambda r,c: f'docx/t/{block["index"]}/{r}/{block["coords"][r][c]}' if (
            c<len(block['coords'][r]) and block['coords'][r][c] is not None) else None
        def heading_address(r,c):
            physical=block['source_coords'][r][c]
            return f'{self.data["baseline_path"]}#docx/t/{block["index"]}/{r}/{physical}' if physical is not None else None
        sections,self.last_section=measure_sections(rows,first,0,topic,heading_address,carried)
        if sections or topic in PRIMARY_TOPICS:
            members,title=[], ''
        if different_issuer:
            scope=None
        details_by_col={}
        common_header={}
        for c in cols:
            common_header.setdefault(local(h,c),[]).append(c)
        processed_headers=set()
        cash_table_safe=True
        if topic=='cashflow':
            cash_table_safe,note_refs=investment_outflow.attached_table_basis(self.facts.component_shares,block,scope,unit)
            scope_evidence=[*scope_evidence,*note_refs]
        for c,(old_end,kind) in cols.items():
            end=self.pairs.get((scope,old_end))
            if not end and any(o==old_end and n!=old_end for (_,o),n in self.pairs.items()):
                # Bound dates only after a reported scope has been identified.
                end=None
            elif end==old_end or (scope and not end and old_end in self.targets[scope]):
                continue
            elif not end and not any(o==old_end and n!=old_end for (_,o),n in self.pairs.items()):
                continue
            key_meta=dict(scope=scope,issuer=self.facts.issuer,unit=unit,topic=topic,period=end,old_period=old_end,
                          period_kind=kind,caption=caption)
            header_addr=local(h,c)
            if not header_addr:
                self.limits.append(dict(location=f'docx/table/{block["index"]}',reason='noneditable_period_header'))
                continue
            shared=common_header[header_addr]
            candidate_col=next((x for x in shared if x not in ratios),c)
            meaningful=any(schedule_topic_matches(f,title) for r,row in enumerate(rows[first:],first) if row
                           for f in self.facts.lookup(label_key(row[0]),topic,scope,end,kind,sections.get(r,(None,None))[0]))
            basis=ratio_basis(rows,h,first,c,topic) if c in ratios else None
            direct_ratio=basis and any(self.facts.ratio(label_key(row[0]),topic,scope,end,kind,basis,sections.get(r,(None,None))[0])
                                       for r,row in enumerate(rows[first:],first) if row)
            from .direct_financial_ratio_schedules import paired_period_header, profitability_cells
            profit_rows=profitability_cells(self.facts.component_shares,block,first,cols,c,scope,old_end,end)
            paired_header=paired_period_header(rows[h][c],old_end,end,scope=scope,unit=unit) if end else None
            structural_safe=all(not row or candidate_col>=len(row) or not compact(row[candidate_col])
                                or local(r,candidate_col) is not None for r,row in enumerate(rows[first:],first))
            unique_period=not sections or sum(p==(old_end,kind) and (i in ratios)==(c in ratios) for i,p in cols.items())==1
            keep=(paired_header==rows[h][c] or profit_rows is None or not (
                (meaningful and unit or direct_ratio or profit_rows) and end and scope and structural_safe and unique_period))
            if topic=='cashflow' and (not cash_table_safe or
                any(not investment_outflow.column_basis(rows,h,first,col,self.facts.issuer,scope,unit) for col in shared)):
                keep=True
            if keep and header_addr not in processed_headers:
                self.limits.append(dict(location=header_addr,reason='historic_column_without_verified_mapping'))
            header_refs=[f'{self.data["baseline_path"]}#{header_addr}','input.json#target/details/target_reporting_periods',*scope_evidence]
            by_row={}
            associated=[i for i,p in cols.items() if i not in ratios and p==cols[c] and i<c]
            denominator_key=ratio_denominator(rows,first,c,associated[-1]) if c in ratios and associated and not keep else None
            for r in range(first,len(rows)):
                row=rows[r]
                if not row or c>=len(row):
                    continue
                loc=local(r,c)
                if not loc:
                    continue
                old=str(row[c] or '')
                key=label_key(row[0])
                if not key:
                    continue
                if closed_details.classification_heading(topic,row):
                    continue
                if (topic=='cashflow' and re.fullmatch(r'(?:经营|投资|筹资)活动产生的现金流量',key)
                        and all(not compact(v) for v in row[1:])):
                    continue
                axis,marker=sections.get(r,(None,None))
                candidates=self.facts.lookup(key,topic,scope,end,kind,axis)
                proven=[f for f in candidates if schedule_topic_matches(f,title)]
                if key.endswith(('资产','负债','权益')) and all(not compact(v) for v in row[1:]):
                    # A blank classification line has no measure. An identically placed account can
                    # still have a reported amount, including an explicit zero in the current statement.
                    headings={'资产','流动资产','非流动资产','负债','流动负债','非流动负债','所有者权益','股东权益'}
                    if key in headings or not (topic=='balance' and unique(proven)):
                        continue
                conflicting_title=len(proven)!=len(candidates)
                unbound_headings=self.facts.section_headings.get((key,topic,scope,end,kind),()) if not axis else ()
                choices=proven if axis or unbound_headings or conflicting_title else [f for f in self.facts.by_key[key] if f['period']==end and
                                             f['issuer'] in (None,self.facts.issuer) and not f.get('axis')]
                info={**key_meta,'label':key,'ratio':c in ratios}
                section_refs=[marker,header_refs[0],f'{self.data["baseline_path"]}#{loc}'] if marker else sorted(unbound_headings)
                if (r==len(rows)-1 and c not in ratios and candidates and (conflicting_title or not unique(candidates))
                        and all(f['topic']==topic for f in candidates)):
                    selected=matched_schedule_total(candidates,members,title)
                    if selected:
                        proven=selected
                        section_refs.extend([header_refs[0],f'{self.data["baseline_path"]}#{loc}'])
                        section_refs.extend(heading_address(i,0) for i in range(first,r))
                        section_refs.extend(p for f in selected for p in f['component_sources'])
                        section_refs.extend(f['subtopic_source'] for f in selected if f.get('subtopic_source'))
                        if block.get('caption_source'):
                            section_refs.append(block['caption_source'])
                        info['schedule_total_verified']=True
                    elif conflicting_title:
                        proven=[]
                if axis:
                    info['axis']=axis
                if unbound_headings:
                    info['unverified_measure']=True
                empty=self.facts.empty.get((key,topic,scope,end,kind),[])
                reported=self.facts.ratio(key,topic,scope,end,kind,basis,axis)
                direct_values={Decimal(f['value']) for f in reported}
                if scope and unit and c not in ratios and amount(old) is not None:
                    self.historical[key].append(dict(source=f'{self.data["baseline_path"]}#{loc}',scope=scope,
                        value=str(amount(old)),unit=unit,period=old_end,period_kind=kind,topic=topic))
                derived=ratio_proof(rows,c,r,denominator_key,self.facts,key_meta) if not sections else None
                if keep:
                    self.add('review','table_cell',loc,old,'historic_column_preserved',refs=header_refs+section_refs,
                             facts=choices,extra={**info,'retain_verified':True},new=old)
                elif r in profit_rows and not (direct_values or derived or proven):
                    new,proof,label=profit_rows[r]
                    self.add('ready','table_cell',loc,old,'financial_ratio_schedule',
                             refs=[*header_refs,*sorted(proof)],new=new,extra=dict(ratio_schedule=dict(
                                 label=label,before=old_end,period=end,scope=scope,unverified=False)))
                elif len(direct_values)>1 or (direct_values and derived and
                        percentage(next(iter(direct_values)),Decimal(100),old)!=derived[0]):
                    conflict_evidence=[*reported,*(derived[1] if derived else [])]
                    self.add('review','table_ratio',loc,old,'reported_ratio_conflict',facts=conflict_evidence,
                             refs=header_refs,extra={**info,'ratio_basis':basis},allowed=['unresolved'])
                    self.limits.append(dict(location=loc,reason='reported_ratio_conflict',evidence=[f['source'] for f in conflict_evidence]))
                elif direct_values:
                    new=percentage(next(iter(direct_values)),Decimal(100),old)
                    if new is None:
                        new=format(next(iter(direct_values)),'f')+'%'
                    self.add('ready' if old!=new else 'unchanged','table_ratio',loc,old,'source_reported_ratio',
                             facts=reported,refs=header_refs,new=new,extra={**info,'ratio_basis':basis})
                elif derived:
                    new,proof=derived
                    self.add('unchanged' if old==new else 'ready','table_ratio',loc,old,'verified_denominator',
                             facts=proof,refs=header_refs,new=new,extra=info)
                elif (key==investment_outflow.COMBINED and topic=='cashflow' and c not in ratios
                      and (cash:=investment_outflow.proved(self.facts.component_shares,block,r,c,first,cols,key_meta))):
                    new,proof=cash
                    self.add('unchanged' if old==new else 'ready','table_cell',loc,old,'verified_investment_cash_outflow',
                             refs=[*proof,*scope_evidence],new=new,extra={**info,'statement_schedule':key})
                elif (key==closed_details.SHORT and topic==closed_details.TAX and c not in ratios
                      and (tax:=closed_details.tax_proof(self.facts.component_shares,block,r,c,key_meta))):
                    cells,proof=tax
                    self.add('review','table_cell',loc,old,'tax_single_component_not_disclosed',
                             refs=proof,extra={**info,'gap_permitted':True})
                    self.add('ready','missing_row',local(r,0),row[0],'verified_tax_composite',refs=proof,
                             new=cells[0],op='insert_row',extra=dict(row_label=cells[0],cells=cells,
                             verified_note_added_row=True,period=end,old_period=old_end))
                elif (not proven and topic=='长期借款' and c not in ratios and '借款、' in key and closed_details.security_class(key)
                      and (loan:=closed_details.loan_proof(self.facts.component_shares,block,r,c,key_meta))):
                    new,proof=loan
                    if amount(old)==amount(new):
                        new=old
                    self.add('unchanged' if old==new else 'ready','table_cell',loc,old,'verified_security_class',
                             refs=proof,new=new,extra={**info,'statement_schedule':topic})
                elif (not proven and topic=='无形资产' and c not in ratios and
                      (intangible:=closed_details.intangible_proof(self.facts.component_shares,block,r,c,key_meta))):
                    from .direct_closed_intangibles import publish
                    publish(self,loc,old,info,intangible)
                elif (not proven and key in ('库存股','汇率变动对现金的影响额','应付票据及应付账款') and c not in ratios
                      and (bridge:=closed_details.primary_proof(self.facts.component_shares,block,r,c,cols,key_meta))):
                    new,proof=bridge
                    self.add('unchanged' if old==new else 'ready','table_cell',loc,old,'verified_statement_bridge',
                             refs=proof,new=new,extra={**info,'statement_schedule':topic})
                elif not proven and empty and c not in ratios:
                    if old.strip() in ('','—','-','–','－'):
                        self.add('unchanged','table_cell',loc,old,'current_source_cell_printed_empty',
                                 refs=empty,new=old,extra=info)
                    else:
                        self.add('review','table_cell',loc,old,'current_source_cell_printed_empty',
                                 refs=empty,extra={**info,'gap_permitted':True})
                elif c not in ratios and unique(proven) and unit and (amount(old) is not None or not old.strip() or old.strip() in ('—','-')):
                    from .direct_amount_display import original_grouping
                    new=shown(proven[0],unit,old)
                    new,style_refs=original_grouping(block,r,c,first,set(cols)-set(ratios),new,self.data['baseline_path'])
                    if amount(old) is not None and amount(old)==amount(new):
                        new=old
                    if topic in ('长期应付款','其他应付款') and key in ('合计','专项应付款','其他应付款'):
                        from .direct_payable_classification_bridges import cited_receipts
                        style_refs=style_refs+sorted(cited_receipts(self.facts.component_shares,info['period'],
                                                                 (f['source'] for f in proven)))
                    self.add('unchanged' if old==new else 'ready','table_cell',loc,old,'locked_source_amount',
                             facts=proven,refs=scope_evidence+section_refs+style_refs,new=new,extra=info)
                    by_row[r]=proven
                else:
                    conflict=bool(c not in ratios and (conflicting_title or proven and not unique(proven)))
                    self.add('review','table_cell',loc,old,'ratio_or_evidence_requires_review',
                             refs=header_refs+section_refs,facts=choices,allowed=['unresolved'] if conflict else None,
                             extra={**info,'gap_permitted':not conflict and (not unique(proven) or c in ratios)})
            if header_addr:
                details_by_col[c]=by_row
                old=str(rows[h][c] or '')
                new=paired_header if paired_header is not None else (relabel(old,old_end,end,kind) if end else None)
                if header_addr not in processed_headers:
                    if keep:
                        self.add('unchanged','period_header',header_addr,old,'historic_column_preserved',refs=header_refs,new=old)
                    elif new and new!=old:
                        header_meta=key_meta if paired_header is None else {**key_meta,'statement_schedule':'paired_reporting_period'}
                        self.add('ready','period_header',header_addr,old,'reporting_column',refs=header_refs,new=new,extra=header_meta)
                        if paired_header is not None:
                            self.operations[-1].update(host_authorized=True,field_binding=dict(kind='paired_reporting_period',old=old,new=new))
                    processed_headers.add(header_addr)
        if not details_by_col or not topic or topic in PRIMARY_TOPICS or sections:
            return
        # Only a self-contained detail schedule with a reconciled sum is safe to extend.
        labels={key for key in keys if key and key not in TOTALS}
        if not labels:
            return
        src=[f for f in self.facts.by_topic[topic] if f['key'] not in labels|TOTALS and f['scope']==scope
             and f['issuer']==self.facts.issuer and f['period'] in self.targets.get(scope,set())]
        total_rows=[r for r in range(first,len(rows)) if rows[r] and label_key(rows[r][0]) in ('总计','合计')]
        anchor=(total_rows[0]-1 if total_rows and total_rows[0]>first else len(rows)-1)
        loc=local(anchor,0)
        if not loc:
            return
        for key in dict.fromkeys(f['key'] for f in src):
            facts=[f for f in src if f['key']==key]
            row_label=facts[0]['label']
            cells=[row_label]
            proof=[]
            possible=block['simple'] and bool(total_rows) and set(cols)==set(range(1,len(rows[anchor])))
            for c,(old_end,kind) in sorted(cols.items()):
                end=self.pairs.get((scope,old_end),old_end)
                hits=self.facts.lookup(key,topic,scope,end,kind)
                members={f['key'] for f in self.facts.by_topic[topic] if self.facts.bound(f,scope,end,kind)}
                totals=self.facts.lookup(label_key(rows[total_rows[0]][0]),topic,scope,end,kind) if total_rows else []
                components=[self.facts.lookup(k,topic,scope,end,kind) for k in members-TOTALS]
                balanced=unique(totals) and all(unique(part) for part in components)
                if balanced:
                    total=lambda f:Decimal(f['value'])*UNIT_SCALE[f['unit']]
                    balanced=sum(total(part[0]) for part in components)==total(totals[0])
                possible &= unique(hits) and bool(unit) and balanced and c not in ratios
                if hits and unit:
                    cells.append(shown(hits[0],unit,rows[anchor][c]))
                    proof.extend(hits)
            extra=dict(row_label=row_label,topic=topic,scope=scope,cells=cells)
            if not possible:
                # Another table in a note may use the same account heading for an aging,
                # counterparty, or subtotal breakdown. A shared topic alone does not
                # establish a missing row in this physical presentation.
                self.limits.append(dict(location=loc,reason='source_row_schedule_not_reconciled',label=row_label,
                                        scope=scope,required_periods=sorted({f['period'] for f in facts}),
                                        evidence=[f['source'] for f in facts]))
                continue
            self.add('ready' if possible else 'review','missing_row',loc,rows[anchor][0],'source_detail_row_missing',
                     facts=proof or facts,new=row_label,op='insert_row',extra=extra,allowed=['insert_row','unresolved'])

    def narrative(self,block,context):
        from .direct_obligations_narrative import build
        build(self,block,context)


def classify_locked_inputs(root,data):
    path=checked_path(root,data['baseline_path'],data.get('baseline_sha256'))
    base=next((m for m in data['materials'] if m['path']==data['baseline_path']),{})
    info=base.get('source_information') or {}
    issuer=compact(data['target'].get('issuer_name'))
    applicable=bool(issuer and info.get('relation')=='same_issuer' and compact(info.get('issuer_name')) in ('',issuer))
    sources,issues=index_sources(root,data,issuer) if applicable else ([],[])
    rules=applicable_knowledge(root,data) if applicable else []
    pairs,targets=reporting_pairs(data,info)
    printed_empty=[item for item in issues if item['reason']=='printed_empty_cell']
    issues=[item for item in issues if item['reason']!='printed_empty_cell']
    builder=Builder(data,Facts(sources,issuer,printed_empty),rules,pairs,targets)
    if applicable:
        context=[]
        blocks=word_content(path)
        claims=[]
        for b in blocks:
            statement=compact(b.get('text',''))
            if re.search(r'(?:本募集说明书|本节|下文|财务数据|财务指标).{0,30}(?:均(?:为|按|取自)|除.{0,12}外).{0,30}(?:合并口径|合并报表|合并财务报表)',statement):
                if '本节' not in statement and scopes(statement)=={'consolidated'}:
                    claims.append({'scope':'consolidated','source':f'{data["baseline_path"]}#docx/p/{b["index"]}'})
        if claims:
            builder.document_scope=claims[0]
        narrative,tables=[],[]
        from .direct_narrative_subjects import enclosing_entity
        entity_sections=[]
        paragraph_positions={}
        for block in blocks:
            if 'rows' in block:
                if entity_sections:
                    block['entity_section']=entity_sections[-1]
                continued=bool(tables and continues_table(tables[-1][0],block,context,previous_topic))
                if continued:
                    context=tables[-1][1]
                caption=next((v for v in reversed(context) if v and not UNIT.search(v)), '')
                if caption in paragraph_positions:
                    block['caption_source']=f'{data["baseline_path"]}#docx/p/{paragraph_positions[caption]}'
                tables.append((block,context,continued))
                previous_topic=metadata(context,issuer)['topic']
                builder.index_historical(block,context)
                context=[]
            else:
                entity_section=enclosing_entity(block,entity_sections)
                if entity_section:
                    block['entity_section']=entity_section
                narrative.append((block,context[-2:]))
                if block['text'].strip():
                    context.append(block['text'])
                    paragraph_positions[block['text']]=block['index']
        from .direct_narrative_series import StatementSeries
        builder.facts.statement_series=StatementSeries(data,builder.facts,pairs,blocks)
        from .direct_component_share import ComponentShares
        builder.facts.component_shares=ComponentShares(root,data,builder.facts.statement_series,blocks)
        from . import direct_period_definitions, direct_statement_schedules
        for table,context,continued in tables:
            direct_period_definitions.bind(builder,table)
            if not direct_statement_schedules.bind(builder,table,context):
                builder.table(table,context,continued)
            else:
                builder.last_section=None
        from . import direct_asset_note_disclosures, direct_financial_ratio_schedules, direct_note_schedule_rollforward
        direct_financial_ratio_schedules.bind_tables(builder,blocks)
        direct_asset_note_disclosures.bind_tables(builder)
        direct_note_schedule_rollforward.bind_tables(builder)
        builder.excluded_statement_refs=defaultdict(set)
        for issue in issues:
            for label in issue.get('excluded_statement_labels',()):
                builder.excluded_statement_refs[label].update(issue['evidence'])
        from . import direct_point_disclosures
        for block,context in narrative:
            first=len(builder.obligations)
            builder.narrative(block,context)
            direct_point_disclosures.bind(builder,block,builder.obligations[first:])
        from .direct_obligations_subsidy import build
        build(builder,blocks)
        from .direct_debt_disclosures import bind_debt_disclosures
        bind_debt_disclosures(root,data,builder,blocks)
        builder.close_source_gaps()
        from . import direct_disclosure_status
        direct_disclosure_status.bind(builder)
        from . import direct_table_introductions
        direct_table_introductions.bind(builder,blocks)
        from . import direct_referenced_note_conflicts
        direct_referenced_note_conflicts.bind(builder,blocks)
        from . import direct_cash_opening_conflict
        direct_cash_opening_conflict.bind(builder,blocks)
        from . import direct_historical_identity_disclosures
        direct_historical_identity_disclosures.bind(builder,blocks)
        from . import direct_issuance_basis
        direct_issuance_basis.bind(builder,blocks)
        from . import direct_issuance_documents
        direct_issuance_documents.bind(root,builder,blocks)
        from . import direct_relationship_disclosures
        direct_relationship_disclosures.bind(builder,blocks)
        from . import direct_balance_change_disclosures
        direct_balance_change_disclosures.bind(builder,blocks)
        from . import direct_flow_changes
        direct_flow_changes.bind(builder,blocks)
        from . import direct_parent_flow_analysis
        direct_parent_flow_analysis.bind(builder,blocks)
        from . import direct_guarantee_disclosures
        direct_guarantee_disclosures.bind(builder,blocks)
        from . import direct_related_guarantees
        direct_related_guarantees.bind(builder,blocks)
        from . import direct_guarantor_solvency
        direct_guarantor_solvency.bind(builder,blocks)
        from . import direct_interim_audit_status
        direct_interim_audit_status.bind(builder,blocks)
        from . import direct_accounting_policy_disclosures
        direct_accounting_policy_disclosures.bind(builder,blocks)
        from . import direct_operating_projects
        direct_operating_projects.bind(builder,blocks)
        from . import direct_operating_fee_history
        direct_operating_fee_history.bind(builder,blocks)
        from . import direct_retained_reporting_series
        direct_retained_reporting_series.bind(builder,blocks)
        from . import direct_retained_compliance_period
        direct_retained_compliance_period.bind(builder,blocks)
        from . import direct_credit_disclosure_period
        direct_credit_disclosure_period.bind(builder,blocks)
        from . import direct_prior_proceeds
        direct_prior_proceeds.bind(builder,blocks)
        from . import direct_bond_interest_disclosure
        direct_bond_interest_disclosure.bind(builder,blocks)
        from . import direct_reporting_assertions
        direct_reporting_assertions.bind(builder,blocks)
        from . import direct_note_period_limits
        direct_note_period_limits.bind(builder,blocks)
    return builder,applicable,sources,issues,printed_empty


def prepare(root):
    root=Path(root).resolve()
    data=load(root/'input.json')
    builder,applicable,sources,issues,printed_empty=classify_locked_inputs(root,data)
    result={name:(OUT/(name+'.json')).as_posix() for name in ('ledger','plan','groups','sources')}
    out=(root/OUT).resolve()
    if not out.is_relative_to(root) or (root/OUT).is_symlink():
        raise ValueError('financial_result_path_unsafe')
    location_ids=defaultdict(list)
    for item in builder.obligations:
        location_ids[item['location']].append(item['id'])
    limits=[]
    seen=set()
    for issue in [*issues,*builder.limits]:
        marker=hashlib.sha256(json.dumps(issue,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:20]
        if marker in seen:
            continue
        seen.add(marker)
        related=[issue['obligation_id']] if issue.get('obligation_id') else location_ids.get(issue.get('location'),[])
        limits.append({**issue,'id':'gap-'+marker,'related_obligations':related})
    debt_index=getattr(builder,'debt_source_index',None)
    ledger=dict(version=1,input_hash=data['input_hash'],baseline_sha256=data['baseline_sha256'],applicable=applicable,
                source_issues=limits,fact_count=len(sources),obligations=builder.obligations,
                source_index=result['sources'],debt_contract_count=len(debt_index['contracts']) if debt_index else 0)
    save(root/result['ledger'],ledger)
    save(root/result['plan'],{'operations':builder.operations})
    save(root/result['groups'],{'version':1,'groups':builder.groups})
    save(root/result['sources'],{'version':1,'input_hash':data['input_hash'],'facts':sources,
                                 'printed_empty':printed_empty,'source_issues':issues,'debt_source_index':debt_index})
    return {**result,'applicable':applicable,'facts':len(sources),'obligations':len(builder.obligations),
            'ready':len(builder.operations),'review':len(builder.groups),'source_issues':len(ledger['source_issues'])}


class FinalLocations:
    """Translate baseline physical positions only for independently checked insertions."""
    def __init__(self,path,operations):
        self.blocks={b['index']:b for b in word_content(path)}
        self.before=defaultdict(list)
        self.after=defaultdict(list)
        self.rows=defaultdict(list)
        for op in operations:
            parts=op['location'].split('/')
            if op['kind']=='insert_after' and len(parts)==3 and parts[1]=='p':
                side=self.before if op.get('position')=='before' else self.after
                side[int(parts[2])].append(op)
            if op['kind']=='insert_row' and len(parts)==5 and parts[1]=='t':
                self.rows[int(parts[2]),int(parts[3])].append(op)

    def block_position(self,block,op=None):
        op=op or {}
        absolute=(block+sum(len(v) for i,v in self.after.items() if i<block)
                  +sum(len(v) for i,v in self.before.items() if i<=block))
        if op.get('kind')=='insert_after' and op.get('position')=='before':
            absolute+=self.before[block].index(op)-len(self.before[block])
        elif op.get('kind')=='insert_after':
            absolute+=1+self.after[block].index(op)
        return absolute

    def row_position(self,block,row):
        return row+sum(len(v) for (b,r),v in self.rows.items() if b==block and r<row)

    def read(self,loc,op=None):
        op=op or {}
        parts=loc.split('/')
        block=int(parts[2])
        absolute=self.block_position(block,op)
        entry=self.blocks.get(absolute,{})
        if parts[1]=='p':
            return entry.get('text')
        row,col=map(int,parts[3:])
        pos=self.row_position(block,row)
        if op.get('kind')=='insert_row':
            pos+=1+self.rows[block,row].index(op)
        data=entry.get('rows',[])
        if op.get('kind')=='insert_column' and op.get('position')=='after' and row==0:
            # A host-proved disclosure column follows the final original column.
            return [r[col+1] for r in data] if data and all(len(r)==col+2 for r in data) else None
        if pos>=len(data):
            return None
        if op.get('kind')=='insert_row':
            return data[pos]
        physical=entry['coords'][pos]
        return data[pos][physical.index(col)] if col in physical else None


def reviewed_value(group,op,actual,index=None):
    if actual is None:
        return False
    if group['kind'].startswith('debt_'):
        from .direct_debt_disclosures import verifies_debt
        return verifies_debt(group,op,actual)
    if op['kind']=='insert_row':
        return (group['kind']=='missing_row' and isinstance(actual,list) and actual==group.get('cells')
                and len(actual)>1 and group.get('structure_verified') is True)
    if actual!=op.get('new') or actual==group['old']:
        return False
    if group['kind']=='narrative':
        from .direct_obligations_narrative import verifies
        return bool(index and group.get('fact_bindings') is not None and verifies(group,op,actual,index))
    if group['kind'] in ('knowledge_disclosure','knowledge_disclosure_gap'):
        from .direct_obligations_subsidy import verifies
        return (op['kind']=='insert_after' and verifies(group,actual)
                and any(k['source'] in op['evidence'] for k in group['knowledge'])
                and all(set(op['evidence']).intersection(calc['numerator_sources'])
                        and set(op['evidence']).intersection(calc['denominator_sources']) for calc in group.get('calculations',[])))
    if PLACEHOLDER.search(actual):
        return bool(group.get('gap_permitted') and group['kind']=='table_cell' and
                    re.fullmatch(r'(?:【|\[)?(?:来源材料未披露|材料缺失|来源冲突|金额|占比)?[，、：:]?待(?:核实|确认|补充|核对)(?:】|\])?',actual.strip()))
    if group['kind']=='period_header':
        return actual==group.get('expected')
    if group['kind']=='table_cell':
        eligible=[f for f in group['facts'] if f['period']==group['period'] and f['scope']==group['scope']
                  and f['period_kind']==group['period_kind'] and f['issuer']==group['issuer'] and f['unit'] in UNIT_SCALE
                  and f['unique_column'] and f['topic']==group['topic'] and f.get('axis')==group.get('axis')]
        return (not group.get('ratio') and group.get('unit') in UNIT_SCALE and unique(eligible)
                and any(f['source'] in op['evidence'] for f in eligible) and amount(actual) is not None
                and amount(actual)==amount(shown(eligible[0],group['unit'],group['old'])))
    return False


def gap_headers(table,row,col,reader):
    """Map the checked physical cell to its logical Word columns before reading each header."""
    if not row:
        return []
    columns=[i for i,physical in enumerate(table['source_coords'][row]) if physical==col]
    measure=re.compile(r'(?:金额|余额|占比|比例|比重|账面余额|账面价值|坏账准备|减值准备)(?:\((?:%|(?:亿|千|万)?元)\))?')
    labels=[]
    for r in range(row):
        if r:
            measures=[compact(v) for v in table['rows'][r][1:] if compact(v)]
            if not measures or not all(measure.fullmatch(v) for v in measures):
                break
        axis=table['source_coords'][r]
        if not columns or any(i>=len(axis) or axis[i] is None for i in columns):
            continue
        values={reader.read(f'docx/t/{table["index"]}/{r}/{axis[i]}') for i in columns}
        if len(values)==1:
            label=values.pop()
            if label:
                labels.append(label)
    return labels


def readable_gap(item, anchors, reader, op):
    """Describe the verified Word location using its printed labels and value."""
    loc=item['location']
    actual=reader.read(loc,op)
    if not isinstance(actual,str):
        return None
    parts=loc.split('/')
    if parts[1]=='p':
        return actual if op and op['kind']=='insert_after' else f'原稿“{actual}”所涉本期资料待核实。'
    block,row,col=map(int,parts[2:])
    table=anchors.blocks[block]
    prior=table['rows'][row]
    coords=table['source_coords'][row]
    label=next((str(v).strip() for v,c in zip(prior,coords) if c is not None and c<col and v
                and re.search(r'[a-zA-Z\u3400-\u9fff]',v)),None)
    # Keep the original table's identity even when a new period or project row was inserted.
    caption=None
    for preceding in range(block-1,max(-1,block-7),-1):
        previous=anchors.blocks.get(preceding,{})
        if 'rows' in previous:
            break
        title=previous.get('text','').strip()
        if re.match(r'^表\s*[0-9一二三四五六七八九十]+',title):
            caption=reader.read(f'docx/p/{preceding}') or title
            break
    metric=item.get('ratio_schedule',{}).get('label') or item.get('label')
    headers=gap_headers(table,row,col,reader)
    labels=list(dict.fromkeys(str(s) for s in (caption or item.get('statement_schedule'),label,metric,*headers) if s))
    subject='，'.join(labels) or f'原表第{row+1}行第{col+1}格'
    return f'{subject}。交付稿列示“{actual or "空白"}”，该项资料待核实。'


def verify(root,document,decisions=None):
    root=Path(root).resolve()
    ledger=load(root/OUT/'ledger.json')
    data=load(root/'input.json')
    checked_path(root,data['baseline_path'],data.get('baseline_sha256'))
    if ledger['input_hash']!=data['input_hash'] or ledger['baseline_sha256']!=data['baseline_sha256']:
        raise ValueError('financial_verification_binding')
    planned=load(root/OUT/'plan.json')['operations']
    groups={g['id']:g for g in load(root/OUT/'groups.json')['groups']}
    submitted=load(root/decisions) if decisions else {}
    issues=[]
    by_id={op['obligation_id']:op for op in planned}
    pending=[]
    retained=[]
    for op in submitted.get('operations',[]):
        ident=op.get('obligation_id')
        if ident in by_id and op==by_id[ident]:
            continue
        g=groups.get(ident)
        if (not g or ident in by_id or op.get('location')!=g['location'] or op.get('kind') not in g['allowed_actions']
                or op.get('old')!=g['old'] or not op.get('evidence') or not set(op['evidence'])<=set(g['evidence'])
                or not isinstance(op.get('new'),str) or not op['new'].strip()):
            issues.append({'id':ident,'code':'unbound_operation'})
            continue
        by_id[ident]=op
    reported={}
    for decision in submitted.get('decisions',[]):
        ident=decision.get('obligation_id')
        if ident in reported or ident not in groups or ident in by_id:
            issues.append({'id':ident,'code':'unbound_decision'})
        else:
            reported[ident]=decision
    reader=FinalLocations(root/document,list(by_id.values()))
    replaced={op['location']:op['new'] for op in by_id.values() if op['kind']=='replace'}
    # Read the locked financial sources and original anchors again. The model's
    # claimed absence, decision packet, and cached source index cannot establish
    # a business limitation or discharge a separately supported amount.
    actual_builder,applicable,_,_,_=classify_locked_inputs(root,data)
    indexed=actual_builder.facts
    physical_groups={g['id']:g for g in actual_builder.groups if g.get('business_questions')}
    actual_items={o['id']:o for o in actual_builder.obligations}
    stored_ids=[o['id'] for o in ledger['obligations']]
    if len(stored_ids)!=len(actual_items) or set(stored_ids)!=actual_items.keys() or ledger['applicable']!=applicable:
        issues.append({'code':'obligation_inventory_mismatch'})
    anchored=[item for item in ledger['obligations'] if item['id'] in by_id and
              item['kind'] in ('narrative','knowledge_disclosure_gap','debt_narrative','table_introduction','financial_assessment_period')]
    anchors=FinalLocations(root/data['baseline_path'],[])
    from . import direct_point_disclosures
    from .direct_debt_disclosures import approved_narrative
    from . import direct_table_introductions
    point_anchors={}
    qualified_ops={o['obligation_id']:o for o in actual_builder.operations if o.get('field_binding',{}).get('kind')
                   in ('financial_assessment_period','note_period_table_cell','closed_interim_report_source')}
    for stored in anchored:
        if stored.get('point_disclosure'):
            ident,loc=stored['id'],stored['location']
            if direct_point_disclosures.approved(actual_items.get(ident),stored,by_id[ident],anchors.read(loc),reader.read(loc)):
                point_anchors[loc]=reader.read(loc)
        elif stored['kind']=='debt_narrative':
            ident,loc=stored['id'],stored['location']
            if approved_narrative(actual_items.get(ident),stored,by_id[ident],anchors.read(loc),reader.read(loc)):
                point_anchors[loc]=reader.read(loc)
        elif stored['kind']=='table_introduction':
            ident,loc=stored['id'],stored['location']
            if direct_table_introductions.verifies(actual_items.get(ident,{}),stored,by_id[ident],reader.read(loc),anchors.read(loc),reader):
                point_anchors[loc]=reader.read(loc)
        elif stored['kind']=='financial_assessment_period':
            ident,loc=stored['id'],stored['location']
            if (actual_items.get(ident)==stored and qualified_ops.get(ident)==by_id[ident]
                    and anchors.read(loc)==stored['old'] and reader.read(loc)==stored['expected']):
                point_anchors[loc]=reader.read(loc)
    for item in ledger['obligations']:
        ident,loc=item['id'],item['location']
        physical=actual_items.get(ident)
        if not physical or any(item.get(k)!=physical.get(k) for k in (
                'status','kind','location','old','expected','reason','retain_verified')):
            issues.append({'id':ident,'location':loc,'code':'obligation_classification_mismatch'})
            continue
        op=by_id.get(ident)
        actual=reader.read(loc,op)
        expected_anchor=point_anchors.get(loc,physical['old'])
        if physical['kind']=='interim_financial_report_status' and physical['reason']=='closed_interim_report_source':
            ok=(physical==item and op and op['kind']=='replace' and op==qualified_ops.get(ident)
                and op['location']==loc and anchors.read(loc)==op['old']==physical['old']
                and reader.read(loc)==op['new']==physical['expected'])
            if ok and physical.get('printed_interim_source'):
                target, statement=physical['printed_interim_source']
                ok=anchors.read(target)==reader.read(target)==statement
            if ok and physical.get('rolling_interim_source'):
                target, prior_statement, current_statement=physical['rolling_interim_source']
                ok=anchors.read(target)==prior_statement and reader.read(target)==current_statement
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'],
                                    disclosure=physical['gap_summary']))
        elif physical['kind'] in ('referenced_note_conflict','balance_change_analysis','flow_change_analysis','parent_flow_analysis',
                                'issuer_relationship_disclosure','interim_financial_report_status',
                                'issuer_outbound_guarantee','issuer_related_guarantee','guarantor_solvency','retained_reporting_series',
                                'retained_compliance_period','credit_disclosure_period','credit_assessment_period','prior_bond_proceeds',
                                'outstanding_bond_interest','reporting_assertion_scope','operating_project_disclosure',
                                'operating_fee_history'):
            ok=(physical['old']==anchors.read(loc) and reader.read(loc)==replaced.get(loc,physical['old'])
                and set(physical['evidence'])==set(item['evidence']) and physical['row_label']==item.get('row_label')
                and all(physical.get(k)==item.get(k) for k in ('account','period','disclosed_gap','gap_summary','placement','anchor_side','already_printed',
                                                                'composition_supported','business_reason_supported','note_period_calculations'))
                and (not op and physical['status']=='unchanged' or op and op['kind']=='insert_after' and
                     op['location']==loc and op.get('position','after')==physical.get('anchor_side','after')
                     and op['old']==physical['old'] and actual==op['new']==physical['expected']
                     and set(op['evidence'])==set(physical['evidence'])))
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'],
                                    disclosure=physical.get('gap_summary') or physical['expected']))
        elif physical['reason']=='schedule_component_calendar_unverified':
            ok=(physical==item and op and op==qualified_ops.get(ident) and anchors.read(loc)==physical['old']
                and actual==physical['expected'])
            if ok:
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'],
                                    disclosure=readable_gap(physical,anchors,reader,op)))
        elif physical['kind']=='financial_assessment_period':
            ok=(physical==item and op==qualified_ops.get(ident)
                and (op is not None or physical['status']=='unchanged') and anchors.read(loc)==physical['old']
                and reader.read(loc)==actual==physical['expected'])
            if ok:
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'],
                                    disclosure=physical['gap_summary']))
        elif physical['kind'] in ('historical_identity_disclosure','accounting_change_declaration'):
            if physical['kind']=='historical_identity_disclosure':
                from .direct_historical_identity_disclosures import verifies as verify_field
            else:
                from .direct_accounting_policy_disclosures import verifies as verify_field
            ok=verify_field(physical,item,op,actual,anchors.read(loc))
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'],
                                    disclosure=physical['gap_summary']))
        elif physical['kind']=='issuance_document_check':
            ok=not op and item==physical and anchors.read(loc)==physical['old'] and reader.read(loc)==expected_anchor
            if ok and not physical['document_confirmed']:
                pending.append(dict(id=ident,location=loc,action='business_confirmation',reason=physical['reason'],
                                    label=physical['row_label'],evidence=physical['evidence'],disclosure=physical['gap_summary']))
        elif physical['kind']=='issuance_pre_issue_basis':
            from . import direct_issuance_basis
            ok=direct_issuance_basis.verifies(physical,item,op,actual,anchors,reader)
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason='current_issuance_terms_to_confirm'))
        elif physical['kind']=='other_income_composition':
            from . import direct_other_income_composition
            ok=direct_other_income_composition.verifies(physical,item,op,actual,anchors.read(loc),reader.read(loc),
                                                       replaced.get(loc,physical['old']))
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'],
                                    disclosure=physical['gap_summary']))
        elif physical['kind']=='subsidy_risk_assessment':
            from . import direct_subsidy_risk
            group=next((g for g in actual_builder.groups if g['id']==ident),None)
            ok=bool(group and reader.read(loc)==expected_anchor and
                    direct_subsidy_risk.verifies(group,groups.get(ident,{}),op,reported.get(ident),actual,anchors.read(loc),
                                                 final_anchor=expected_anchor))
            if ok and not op:
                retained.append(dict(id=ident,location=loc,disclosure=group['suggested_retain']))
        elif physical['kind']=='knowledge_disclosure' and op:
            group=next((g for g in actual_builder.groups if g['id']==ident),None)
            ok=bool(group and op['location']==loc and op['old']==physical['old']==anchors.read(loc)
                    and reader.read(loc)==expected_anchor and set(op['evidence'])<=set(group['evidence'])
                    and reviewed_value(group,op,actual))
        elif physical['kind']=='debt_narrative':
            ok=approved_narrative(physical,item,op,anchors.read(loc),actual)
        elif physical['kind'] in ('debt_historical_conflict','debt_scope_gap'):
            ok=(approved_narrative(physical,item,op,anchors.read(loc),actual) and reader.read(loc)==expected_anchor
                and physical.get('gap_summary')==item.get('gap_summary'))
            if ok and physical.get('disclosed_gap'):
                gap=dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason'])
                if physical.get('gap_summary'):
                    gap['disclosure']=physical['gap_summary']
                pending.append(gap)
        elif physical['kind'] in ('table_introduction','table_periods_note'):
            ok=direct_table_introductions.verifies(physical,item,op,actual,anchors.read(loc),reader)
            if physical['kind']=='table_periods_note':
                ok=ok and reader.read(loc)==expected_anchor
        elif physical.get('point_disclosure') or item.get('point_disclosure'):
            ok=direct_point_disclosures.approved(physical,item,op,anchors.read(loc),actual)
            ok=ok and physical.get('table_introduction')==item.get('table_introduction')
            if ok and physical.get('table_introduction'):
                ok=direct_table_introductions.verifies(physical,item,op,actual,anchors.read(loc),reader)
        elif physical.get('historical_share_conflict') or item.get('historical_share_conflict'):
            ok=bool(op and physical.get('historical_share_conflict')==item.get('historical_share_conflict') and
                    op['kind']=='insert_after' and op['location']==loc and physical['expected']==op['new']==actual and
                    op['old']==physical['old']==anchors.read(loc) and reader.read(loc)==expected_anchor and
                    item.get('documentary_gaps')==physical['documentary_gaps'] and
                    set(op['evidence'])==set(item['evidence'])==set(physical['evidence']))
            if ok:
                pending.extend(dict(id=ident,location=loc,action='disclosed_source_gap',**g) for g in physical['documentary_gaps'])
        elif physical.get('ratio_schedule') or item.get('ratio_schedule'):
            from . import direct_financial_ratio_schedules
            ok=direct_financial_ratio_schedules.verifies(physical,item,op,actual)
            if ok and physical['kind']=='narrative':
                ok=anchors.read(loc)==physical['old'] and reader.read(loc)==expected_anchor
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason']))
        elif physical.get('verified_note_added_row') or item.get('verified_note_added_row'):
            from .direct_note_schedule_rollforward import verify_added_row
            ok=verify_added_row(physical,item,op,actual) and anchors.read(loc)==physical['old']
        elif any(physical.get(k) or item.get(k) for k in ('statement_schedule','verified_definition')):
            ok=(all(physical.get(k)==item.get(k) for k in ('statement_schedule','verified_definition')) and
                set(physical['evidence'])==set(item['evidence']) and actual==physical['expected'] and
                (not op if physical['status']=='unchanged' else op and op['kind']=='replace' and
                 op['old']==physical['old'] and op['new']==actual and op['location']==loc and
                 set(op['evidence'])==set(physical['evidence'])))
            if ok and physical.get('disclosed_gap'):
                pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason=physical['reason']))
        elif ident in physical_groups or item.get('business_questions'):
            physical=physical_groups.get(ident)
            questions=physical['business_questions'] if physical else []
            decision=reported.get(ident,{})
            ok=bool(questions and not op and decision.get('action')=='retain' and loc==physical['location'] and
                    item.get('business_questions')==questions and item.get('unbound_fields')==physical['unbound_fields'] and
                    physical['old']==item['old']==anchors.read(loc) and reader.read(loc)==expected_anchor and
                    decision.get('reason')==item.get('suggested_retain')==physical['suggested_retain'] and
                    set(decision.get('evidence',[]))==set(item['evidence'])==set(physical['evidence']))
            if ok:
                pending.extend(dict(id=ident,location=loc,action='business_confirmation',**q) for q in questions)
            else:
                pending.append({'id':ident,'location':loc,'action':reported.get(ident,{}).get('action','missing')})
        elif physical['reason']=='historical_scope_exclusion' and loc in point_anchors:
            ok=(not op and actual==expected_anchor and physical['old']==anchors.read(loc)
                and physical.get('excluded_fields')==item.get('excluded_fields')
                and set(physical['evidence'])==set(item['evidence']))
        elif item['status']=='unchanged' or item.get('retain_verified'):
            ok=actual==item['expected']
            if physical['reason']=='current_note_flow_at_printed_value':
                ok=ok and not op and item.get('note_flow_fields')==physical['note_flow_fields'] and set(
                    item.get('evidence',()))==set(physical['evidence'])
            if ok and item.get('unverified_measure'):
                pending.append(dict(id=ident,location=loc,action='historical_measure_unverified',
                                    old_period=item['old_period'],period=item['period']))
        elif item['status']=='ready' and op:
            ok=actual==(op['cells'] if op['kind']=='insert_row' else op['new'])
            if item['kind'] in ('narrative','knowledge_disclosure_gap'):
                from .direct_obligations_narrative import verifies as verify_narrative
                from .direct_obligations_subsidy import verifies_gap
                validator=verify_narrative if item['kind']=='narrative' else verifies_gap
                ok=(ok and op.get('location')==loc and op.get('old')==item['old']==anchors.read(loc)
                    and reader.read(loc)==expected_anchor and validator(item,op,actual,indexed)
                    and physical.get('note_calendar_limited')==item.get('note_calendar_limited'))
                if ok:
                    pending.extend(dict(id=ident,location=loc,action='disclosed_source_gap',**g)
                                   for g in item.get('documentary_gaps',[]))
                    if physical.get('note_calendar_limited'):
                        pending.append(dict(id=ident,location=loc,action='disclosed_source_gap',reason='note_calendar_unverified',
                                            disclosure=actual))
            elif item.get('disclosed_gap') and ok:
                pending.append({'id':ident,'location':loc,'action':'disclosed_source_gap','reason':item['reason']})
        elif op:
            ok=reviewed_value(groups[ident],op,actual,indexed)
            if op['kind']=='insert_after':
                ok=ok and reader.read(loc)==replaced.get(loc,item['old'])
            if ok and (groups[ident].get('gap_permitted') and PLACEHOLDER.search(actual) or
                       groups[ident]['kind']=='knowledge_disclosure_gap'):
                pending.append({'id':ident,'location':loc,'action':'disclosed_source_gap','reason':item['reason']})
            if ok and groups[ident]['kind']=='narrative':
                ok=anchors.read(loc)==item['old'] and (op['kind']!='insert_after' or reader.read(loc)==expected_anchor)
            if ok and groups[ident]['kind']=='narrative':
                pending.extend(dict(id=ident,location=loc,action='disclosed_source_gap',**g)
                               for g in item.get('documentary_gaps',[]))
        else:
            # A reported gap remains pending and cannot satisfy an applicable disclosure.
            pending.append({'id':ident,'location':loc,'action':reported.get(ident,{}).get('action','missing')})
            ok=False
        if not ok:
            issues.append({'id':ident,'location':loc,'kind':item['kind'],'code':'disclosure_unverified'})
    if applicable and not actual_items:
        issues.append({'code':'no_financial_disclosures_identified'})
    if applicable and not any(ident not in physical_groups and op['kind'] in ('replace','insert_row','insert_after')
                                        for ident,op in by_id.items()):
        issues.append({'code':'no_verified_current_period_edits'})
    for gap in pending:
        if gap['action']=='disclosed_source_gap' and not any(gap.get(k) for k in ('disclosure','missing_fields','missing_periods','label')):
            physical=actual_items[gap['id']]
            detail=readable_gap(physical,anchors,reader,by_id.get(gap['id']))
            if detail:
                gap['disclosure']=detail
    from .direct_disclosure_locations import describe_check
    source_issues=describe_check(root,data,anchors,reader,actual_items,by_id,pending,ledger['source_issues'],retained)
    return dict(ok=not issues,checked=len(ledger['obligations']),issues=issues,pending=pending,
                required_unresolved_count=len({i['id'] for i in issues if i.get('code')=='disclosure_unverified'}),
                documentary_gap_count=sum(p.get('action')=='disclosed_source_gap' for p in pending),
                source_issues=source_issues,retained=retained)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['prepare','verify'])
    parser.add_argument('--root',default='.')
    parser.add_argument('--document')
    parser.add_argument('--decisions')
    args=parser.parse_args(argv)
    if args.action=='verify' and not args.document:
        parser.error('verify requires --document')
    result=prepare(args.root) if args.action=='prepare' else verify(args.root,args.document,args.decisions)
    print(json.dumps(result,ensure_ascii=False))
    return 0 if result.get('ok',True) else 1


if __name__=='__main__':
    raise SystemExit(main())
