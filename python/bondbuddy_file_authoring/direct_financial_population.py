"""Independent original population defaults for pending literal preservation only.

These declarations never create financial keys or certify source values. Their
literal document/section domain and accepted revision view are required.
"""
import copy,re
from collections import Counter,defaultdict
from lxml import etree as E
from .word_patch import q,paragraph_text
from .financial.primitives import compact,semantic_text
from .financial.semantic_rules import REVIEW_RULES

TABLE='{urn:bondbuddy:population-context}table'
ORIGIN='{urn:bondbuddy:population-context}block'


def _heading(node,text,issuer):
    value=compact(semantic_text(text,(issuer,)));m=re.match(r'^第[零一二三四五六七八九十百千\d]+([章节])(.+)$',value)
    level=None;outline=node.find(q('pPr')+'/'+q('outlineLvl'));style=node.find(q('pPr')+'/'+q('pStyle'))
    try:
        if outline is not None:level=int(outline.get(q('val')))
    except (ValueError,TypeError):return None
    if level is None and style is not None:
        styled=re.fullmatch(r'(?:heading|标题)([1-9]\d*)',style.get(q('val'),''),re.I)
        if styled:level=int(styled[1])-1
    if m:return {'kind':m[1],'title':m[2],'literal':value,'style_level':level}
    if level is None:return None
    title=re.sub(r'^(?:[一二三四五六七八九十]+[、.]|\(?\d+\)?[、.])','',value)
    return {'kind':None,'title':title,'literal':value,'style_level':level}


def _domain(prefix,rule):
    prefix=prefix.strip('，,:：')
    if re.fullmatch(rule['document']+r'(?:中)?',prefix):return ('document',None)
    if re.fullmatch(rule['document']+rule['relative_other_chapters'],prefix):return ('other_roots',None)
    current=re.fullmatch(r'本([章节])(?:中)?',prefix)
    if current:return (current[1],None)
    named=re.fullmatch(rule['document']+r'(?:下述|以下|下列)(.+)',prefix)
    if named is None:named=re.fullmatch(rule['document']+r'(.+?)(?:章节|部分)中',prefix)
    if named:
        raw=named[1];values=(raw[:-1],raw) if raw.endswith('中') else (raw,);refs=[]
        for value in values:
            value=re.sub(r'(?:章节|部分|章|节)$','',value)
            if re.fullmatch(rule['relative_section_reference'],value):return ('unknown',None)
            value=value.strip('“”"《》「」')
            if value and value not in refs:refs.append(value)
        return ('named',tuple(refs))
    return ('unknown',None)


def _declarations(text,issuer):
    rule=REVIEW_RULES['original_population_context'];subject=r'(?P<partial>部分|主要|其中)?'+rule['subject'];tail=subject+rule['copula']+r'(?P<assertion>.+)'
    for clause in re.split(r'[。；;!?！？\n]+',semantic_text(text,(issuer,))):
        value=compact(clause).strip('，,')
        if not value or not re.search(rule['copula'],value):continue
        match=re.fullmatch(r'(?P<prefix>.*?)'+rule['condition']+r'[,，]?(?:则)?'+tail,value)
        conditional=bool(match)
        if match is None:match=re.fullmatch(rule['condition']+r'[,，](?P<prefix>'+rule['document']+r'(?:中)?|本[章节](?:中)?)(?:的)?'+tail,value);conditional=bool(match)
        if match is None:match=re.fullmatch(r'(?P<prefix>'+rule['document']+r'(?:中)?|本[章节](?:中)?)(?:的)?'+tail,value)
        if match is None:continue
        domain,reference=_domain(match['prefix'],rule);population=re.fullmatch(rule['population'],match['assertion']);sc=None
        if conditional and not match['partial'] and population:sc='parent' if population[1]=='母公司' else 'consolidated'
        yield {'domain':domain,'reference':reference,'scope':sc,'literal':value}


def _relative_root(stack,counts):
    # Relative exclusion needs a literal, unique, explicitly typed root.
    # A numbering-inferred level may restrict a domain, never grant this one.
    if not stack:return None
    root=stack[0]
    if root['level']!=0 or root['style_level']!=0:return None
    if any(counts.get(alias)!=1 for alias in {root['title'],root['literal']}):return None
    return root


def accepted_bindings(root,issuer,block_attribute=None,table_tag=None):
    """Read an independently accepted XML tree; source reader supplies its own origins."""
    body=root.find(q('body'));texts={};heads={};style_levels=defaultdict(set)
    for index,node in enumerate(body):
        if node.tag!=q('p'):continue
        text=paragraph_text(node);texts[index]=text;heading=_heading(node,text,issuer)
        if heading:
            heading['index']=index;heading['physical']=int(node.get(block_attribute,str(index))) if block_attribute else index;heads[index]=heading
            if heading['kind'] and heading['style_level'] is not None:style_levels[heading['kind']].add(heading['style_level'])
    counts=Counter(alias for h in heads.values() for alias in {h['title'],h['literal']});stack=[];declarations=[];result={}
    for index,node in enumerate(body):
        if index in heads:
            heading=heads[index];level=heading['style_level']
            if level is None:
                observed=style_levels.get(heading['kind'],set());level=next(iter(observed)) if len(observed)==1 else 0 if heading['kind']=='章' else 1
            heading['level']=level
            while stack and stack[-1]['level']>=level:stack.pop()
            stack.append(heading)
        if node.tag==q('p'):
            for declaration in _declarations(texts[index],issuer):
                domain=declaration['domain']
                if domain in ('章','节'):
                    anchors=[h for h in stack if h['kind']==domain] or stack[-1:];declaration={**declaration,'anchor':anchors[-1]['index'] if anchors else None}
                elif domain=='other_roots':
                    anchor=_relative_root(stack,counts)
                    declaration={**declaration,'anchor':anchor if anchor is not None and stack[-1] is anchor else None}
                declarations.append(declaration)
            continue
        if node.tag not in (q('tbl'),table_tag):continue
        applicable=[];ambiguous=False
        for declaration in declarations:
            domain=declaration['domain'];depth=0;witness=None;root_blocks=None
            if domain=='unknown':ambiguous=True;break
            if domain=='other_roots':
                anchor=declaration.get('anchor');target=_relative_root(stack,counts)
                if anchor is None or target is None:ambiguous=True;break
                if target['index']==anchor['index']:continue
                witness=(declaration['literal'],anchor['literal'],anchor['style_level'],target['literal'],target['style_level'])
                root_blocks=(declaration['literal'],anchor['physical'],anchor['style_level'],target['physical'],target['style_level'],target['literal'])
            if domain=='named':
                refs=[ref for ref in declaration['reference'] if counts.get(ref)]
                if len(refs)!=1 or counts[refs[0]]!=1:ambiguous=True;break
                places=[j for j,h in enumerate(stack) if refs[0] in (h['title'],h['literal'])]
                if not places:continue
                depth=places[-1]+1
            elif domain in ('章','节'):
                if declaration.get('anchor') is None:ambiguous=True;break
                places=[j for j,h in enumerate(stack) if h['index']==declaration['anchor']]
                if not places:continue
                depth=places[-1]+1
            if declaration['scope'] is None:ambiguous=True;break
            applicable.append((depth,declaration['scope'],domain,witness,root_blocks))
        physical=int(node.get(block_attribute,str(index))) if block_attribute else index
        if ambiguous:result[physical]={'version':REVIEW_RULES['original_population_context']['version'],'status':'ambiguous','scope':None};continue
        if not applicable:continue
        nearest=max(row[0] for row in applicable);values={row[1] for row in applicable if row[0]==nearest}
        result[physical]={'version':REVIEW_RULES['original_population_context']['version'],'status':'proven' if len(values)==1 else 'ambiguous','scope':next(iter(values)) if len(values)==1 else None}
        witnesses=tuple(sorted({row[3] for row in applicable if row[0]==nearest and row[3] is not None}))
        if witnesses:
            result[physical]['relative_witness']=witnesses
            result[physical]['relative_root_blocks']=tuple(sorted({row[4] for row in applicable if row[0]==nearest and row[4] is not None}))
    return result


def original_bindings(root,issuer):
    """Accept only a paragraph skeleton; table cells cannot declare global defaults."""
    from .check import resolve_revisions
    clone=E.Element(q('document'));body=E.SubElement(clone,q('body'))
    for index,node in enumerate(root.find(q('body'))):
        if node.tag==q('p'):selected=copy.deepcopy(node)
        elif node.tag==q('tbl'):selected=E.Element(TABLE)
        else:continue
        selected.set(ORIGIN,str(index));body.append(selected)
    resolve_revisions(clone,True)
    return accepted_bindings(clone,issuer,ORIGIN,TABLE)
