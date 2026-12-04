"""Resolve the legal person named by a paragraph or its enclosing Word heading."""
import re

from .direct_source_facts import compact
from .direct_source_facts import FOREIGN, scopes


ENTITY_HEADING = re.compile(r'^(?:(?:[（(][一二三四五六七八九十\d]+[）)]|[一二三四五六七八九十\d]+[、.．])\s*)?'
                            r'([\u3400-\u9fffA-Za-z0-9（）()]{2,45}(?:有限责任公司|有限公司|股份公司|集团公司|合伙企业))$')
ISSUER = re.compile(r'发行人(?!的?(?:子公司|关联方|担保人))')
STATEMENT_CITATION = re.compile(r'^(?:根据|依据|据)(?:发行人|本公司|本集团)(?:的)?(?:合并|母公司)'
                                r'(?:财务报表|资产负债表|利润表|损益表|现金流量表)(?:列示|披露|所列|显示)?(?:[,，]|$)')


def issuer_named(text, issuer):
    return bool(ISSUER.search(compact(text).replace(issuer, '发行人')))


def cites_actual_statement(sentence, issuer):
    """Identify a fresh assertion grounded explicitly in the named issuer's primary statement."""
    return bool(STATEMENT_CITATION.match(compact(sentence).replace(issuer,'发行人')))


BACK_REFERENCE=re.compile(r'(?:以上|上述|前述|上列|该项|上述各项|本组|本段)(?:所列|披露的|相关|各项|财务|全部)?'
                          r'(?:数据|数字|指标|金额|比率|数值|测算|结果|比例|口径)|(?:数据|指标|金额|比率)均(?:为|按|系)|'
                          r'^(?:均系|均按|仅按|仅为|按.{1,24}口径(?:计算|编制))')
NON_ACTUAL_BASIS=re.compile(r'假设|情景|模拟|备考|预算|计划|预测|预估|估算|预计|行业(?:均值|平均)|担保人|担保方|子公司|关联方|其他主体|'
                           r'并非|不代表|不以|(?:未|不)(?:采用|使用|含|属于|包括)|非(?:合并|实际)|'
                           r'(?:有限责任公司|有限公司|股份公司|集团公司|合伙企业)')
NAMED_REFERENCE=re.compile(r'(?:以上|上述|前述|上列|该项|该|本组|本段)([^，,。；;：:]+?)'
                           r'(?=均?(?:并非|不代表|未|不|取自|来自|为|系|按|根据|依据|采用|使用|属于|以|由))')


def refers_to_assertion(clause,metric_names):
    if BACK_REFERENCE.search(clause):
        return True
    named=NAMED_REFERENCE.search(clause)
    if not named:
        return False
    for metric in metric_names:
        family=re.sub(r'(?:周转率|比率|占比|比重)$','',metric)
        if metric in named[1] or family and family in named[1]:
            return True
    return False


def following_basis_matches(sources,block,tail,scope,metric_names):
    """Resolve declarations that explicitly qualify the preceding figures across a sentence or paragraph break."""
    immediate=True
    for piece in re.split(r'[；;。！？!?]',compact(tail).replace(sources.issuer,'发行人')):
        if not piece.strip('，,、'):
            continue
        clauses=[c for c in re.split('[，,、]',piece) if c]
        governing=[c for c in clauses if refers_to_assertion(c,metric_names) or immediate and
                   re.search(r'(?:口径(?:编制|计算|列示)|(?:按|根据).{1,15}口径|为(?:管理层)?(?:预测|估算|预算)结果)',c)]
        for c in governing:
            if NON_ACTUAL_BASIS.search(c) or FOREIGN.search(c) or scopes(c)-{scope}:
                return False
        if not governing and not immediate:
            return True
        immediate=False
    for index in range(block['index']+1,max(sources.blocks)+1):
        nxt=sources.blocks.get(index,{})
        if 'rows' in nxt or nxt.get('heading_level') is not None:
            break
        text=compact(nxt.get('text')).replace(sources.issuer,'发行人')
        if not text:
            continue
        clause=re.sub(r'^(?:注|说明|口径说明)[:：]','',re.split(r'[；;。！？!?]',text,maxsplit=1)[0])
        if not refers_to_assertion(clause,metric_names):
            break
        if NON_ACTUAL_BASIS.search(clause) or FOREIGN.search(clause) or scopes(clause)-{scope}:
            return False
    return True


def enclosing_entity(block, sections):
    """Keep legal-person ancestors until a heading at their own or a higher level closes them."""
    if not block.get('toc_entry'):
        title = ENTITY_HEADING.fullmatch(compact(block['text']))
        level = block.get('heading_level')
        if title or level is not None:
            # Unstyled company names are peers below a genuine outline heading.
            depth = 100 if level is None else level
            while sections and sections[-1]['level'] >= depth:
                sections.pop()
            if title:
                sections.append(dict(name=title[1], level=depth, index=block['index']))
    return sections[-1] if sections else None
