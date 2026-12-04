"""Resolve the legal person named by a paragraph or its enclosing Word heading."""
import re

from .direct_source_facts import compact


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
