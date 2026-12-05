"""Update a glossary's reporting window when the accepted periods and issuer statements agree."""
import re
from .direct_source_facts import DATE,compact,periods
from .period_definitions import CURRENT_INTRO,GLOSSARY_TITLE


TERM=re.compile(r'(?:(?:报告期(?:间)?|(?:最近|近)[一二两三四五六七八九十\d]+年(?:及|又|和)一期)(?:各期末|末)?)(?:[、,](?:最近|近)[一二两三四五六七八九十\d]+年及一期末?)?')
SEPARATORS=re.compile(r'^[、,及和与至]+$')
OWNER_LABELS={'发行人','本公司'}
TITLE_PREFIX=re.compile(r'^第[一二三四五六七八九十百\d]+[章节篇]')
EXTERNAL=re.compile(r'上次|前次|前期|历次|历史|往期|上一期|原合同|原协议|担保人|担保方|子公司|关联方|附件|附录|引用|摘录|协议|合同')


def current_glossary(builder,block):
    """Prove the document using the heading, its enclosing outline, intro and the issuer definition."""
    sources=builder.facts.component_shares
    issuer=sources.issuer
    entity=block.get('entity_section')
    if entity and entity['name']!=issuer:
        return []
    preceding=[b for i,b in sources.blocks.items() if i<block['index'] and
               ('rows' in b or b.get('text','').strip())]
    if len(preceding)<2:
        return []
    title,intro=preceding[-2:]
    if (title.get('toc_entry') or intro.get('toc_entry') or not GLOSSARY_TITLE.fullmatch(compact(title.get('text')))
            or not CURRENT_INTRO.fullmatch(compact(intro.get('text')))):
        return []
    ancestors=[]
    for b in preceding[:-2]:
        level=b.get('heading_level')
        if level is None or b.get('toc_entry'):
            continue
        while ancestors and ancestors[-1]['heading_level']>=level:
            ancestors.pop()
        ancestors.append(b)
    level=title.get('heading_level')
    if level is not None:
        ancestors=[b for b in ancestors if b['heading_level']<level]
    # A nested heading belongs to its instrument. Unknown ancestors have no
    # authority to restate the prospectus's reporting window.
    for b in ancestors:
        name=TITLE_PREFIX.sub('',compact(b['text']))
        if name not in ('本募集说明书','募集说明书',issuer) and not (
                name.startswith(issuer) and name.endswith('募集说明书') and not EXTERNAL.search(name)):
            return []
    if len(preceding)>2:
        prev=preceding[-3]
        text=compact(prev.get('text'))
        if (not prev.get('toc_entry') and text and len(text)<=75 and
                (EXTERNAL.search(text) or '有限公司' in text and issuer not in text)):
            return []
    refs=[sources.para(b['index']) for b in [*ancestors,title,intro]]
    owners=[]
    for r,row in enumerate(block['rows']):
        if len(row)!=3 or compact(row[1])!='指':
            continue
        aliases=set(re.split(r'[/、,及和与]',compact(row[0])))
        if not aliases.intersection(OWNER_LABELS):
            continue
        if compact(row[2])!=issuer or not all(sources.cell(block,r,c) for c in range(3)):
            return []
        owners.extend(sources.cell(block,r,c) for c in range(3))
    return refs+owners if owners else []


def signed_window(builder,calendar,kind):
    source_sets={tuple(sorted(before for scope,before in builder.pairs if scope==s)) for s,_ in builder.pairs}
    if len(source_sets)!=1 or tuple(sorted(calendar))!=next(iter(source_sets)):
        return None
    windows={(before,after) for (_,before),after in builder.pairs.items() if before!=after}
    if len(windows)!=1:
        return None
    old,end=next(iter(windows))
    topic='balance' if kind=='point' else 'income'
    facts=[f for f in builder.facts.by_topic[topic] if f.get('issuer_statement_evidence') and '#xlsx/' in f['source']
           and builder.pairs.get((f['scope'],old))==end and builder.facts.bound(f,f['scope'],end,kind)]
    if not facts:
        return None
    refs=sorted({r for f in facts for r in f['issuer_statement_evidence']})
    return old,end,[facts[0]['source'],*refs]


def bind(builder,block):
    from .direct_obligations import relabel
    rows=block['rows']
    if not any(len(row)==3 and TERM.fullmatch(compact(row[0])) for row in rows):
        return
    scope_refs=current_glossary(builder,block)
    if not scope_refs:
        return
    sources=builder.facts.component_shares
    for r,row in enumerate(rows):
        # A new subtable introduced inside a single Word table no longer
        # shares the owner/definition established by the table's opening.
        labels={compact(v) for v in row if compact(v)}
        if len(labels)==1 and EXTERNAL.search(next(iter(labels))):
            break
        if len(row)!=3 or not TERM.fullmatch(compact(row[0])) or compact(row[1]) not in ('','指'):
            continue
        marker_refs=[sources.cell(block,r,1)]
        value=compact(row[2])
        parsed=periods(value)
        if len(parsed)<2 or len({d for d,_,_ in parsed})!=len(parsed) or len({k for _,k,_ in parsed})!=1:
            continue
        if compact(row[0]).endswith('末') and parsed[0][1]!='point':
            continue
        if not compact(row[1]):
            prior=rows[r-1] if r else []
            if (len(prior)!=3 or compact(prior[1])!='指' or compact(row[0])!=compact(prior[0])+'末'
                    or [(d,k) for d,k,_ in periods(prior[2])]!=[(d,'flow') for d,_,_ in parsed]):
                continue
            marker_refs.extend(sources.cell(block,r-1,c) for c in range(3))
        if not all(marker_refs):
            continue
        skeleton=DATE.sub('#',value)
        separators=skeleton.split('#')
        if separators[0] or separators[-1] or not all(SEPARATORS.fullmatch(s) for s in separators[1:-1]):
            continue
        match=signed_window(builder,[d for d,_,_ in parsed],parsed[0][1])
        coords=block['coords'][r]
        if not match or coords[2] is None:
            continue
        old,end,refs=match
        if old not in {d for d,_,_ in parsed}:
            continue
        loc=f'docx/t/{block["index"]}/{r}/{coords[2]}'
        refs=sorted({*refs,*scope_refs,*marker_refs,sources.cell(block,r,0),sources.cell(block,r,2),
                     'input.json#source_reporting_periods','input.json#target/details/target_reporting_periods'})
        text=relabel(row[2],old,end,parsed[0][1])
        if text!=row[2]:
            builder.add('ready','period_header',loc,row[2],'verified_reporting_window_definition',refs=refs,new=text,
                        extra=dict(verified_definition=compact(row[0])))
