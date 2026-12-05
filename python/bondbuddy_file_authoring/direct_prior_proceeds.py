"""Reconcile actual use of earlier bond proceeds at the historical disclosure of each issue."""
from collections import defaultdict
import re

from . import direct_bond_carrying_values as bonds
from .direct_credit_disclosure_period import CONDITION, MONEY, OTHER_SECTION, OWNER, UNRELIABLE, material_lines, section_key
from .direct_obligations_narrative import dated
from .direct_relationship_disclosures import attached_disclosure
from .direct_retained_compliance_period import reporting_window
from .direct_source_facts import compact


MANDATE = re.compile(r'(?:前次|历次)(?:公司)?债券(?:应|须|应当)?逐只(?:更新|核对|核实)实际使用[、,]余额[、,]专户(?:及|和)变更程序')
DISABLED = re.compile(r'不适用|无需|不必|停用|废止|反例|示例')
USE_SECTION = re.compile(r'(?:前次|历次|已发行)(?:公司)?债券募集资金(?:实际)?使用(?:情况|进度)?')
ACTUAL = re.compile(r'(?:截至(?:目前|当时|[^。;]{3,18}?末)[,]?)?(?:该[期券笔](?:债券)?|本[期次]债券)?募集资金'
                    r'(?:扣除发行费用后[,]?|在扣除发行费用后[,]?|已|实际|累计|已实际)*'
                    r'(?:将[\d,.]+(?:亿元|万元|元))?(?:已)?用于')
FIELDS = {
    '实际使用进度': re.compile(r'累计(?:已)?实际使用(?:金额)?(?:为)?' + MONEY),
    '实际用途': re.compile(r'实际(?:用于|用途为)(?!待核|未知|不详|未披露)[^,。;]{2,55}'),
    '专户未用余额': re.compile(r'(?:募集资金)?(?:专项账户|专户)(?:未用)?余额(?:为)?' + MONEY),
    '用途变更程序': re.compile(r'用途(?:未发生变更|未变更|已(?:按|经)[^,。;]{2,45}(?:批准|通过|审议)(?:后)?变更)'),
}
WITHDRAW = r'(?:现已|已(?:经|被|予以)?|予以)?(?:撤回|撤销|作废)|不再有效'
REPORT = r'募集资金(?:实际)?使用(?:情况)?(?:说明|报告|确认函|核查结论)'
TITLE = re.compile(r'《([^《》]+)》')
NOTICE_PREFIX = r'(?:(?:更正说明|补充说明|更正公告|说明)[:])?'
RELATIVE = re.compile(NOTICE_PREFIX+r'(?:上述|前述|以上|该|本)(?:'+REPORT+r'|说明|结论)(?:'+WITHDRAW+r')')
FIELD_NAME = {'实际使用进度': '累计实际使用金额|实际使用进度', '实际用途': '实际用途',
              '专户未用余额': '(?:专户|专项账户)(?:未用)?余额', '用途变更程序': '用途变更程序'}


def report_withdrawal(line, issuer, cutoff, issues):
    head = re.split(r'[;。]|,(?=原说明|须|需|另行)', line, maxsplit=1)[0].rstrip('.')
    if CONDITION.search(head) or UNRELIABLE.search(head):
        return None
    head = re.sub('^'+NOTICE_PREFIX, '', head)
    if RELATIVE.fullmatch(head):
        return 'relative', None, None, set(FIELDS)
    for name in issues:
        bond = rf'(?:“{re.escape(name)}”|《{re.escape(name)}》|{re.escape(name)})'
        who = re.escape(issuer)
        when = '截至'+cutoff
        # A notice may withdraw a whole filing or just an identified field in it.
        subject = REPORT + r'(?:《(?P<title>[^《》]+)》)?(?:中(?:的)?(?P<field>[^,。;]+?))?'
        for pattern in (who+rf'(?:现|明确)?(?:撤回|撤销){when}的?'+bond+subject,
                        when+','+who+'的?'+bond+subject+'(?:'+WITHDRAW+')'):
            match = re.fullmatch(pattern, head)
            if match:
                field = match['field']
                targets = {k for k,v in FIELD_NAME.items() if not field or re.fullmatch(v,field)}
                if targets:
                    return 'identified', name, match['title'], targets
    return None


def current_reports(sources, day, issues):
    """Keep declarations with their full instrument, source, issuer and cutoff; a later withdrawal invalidates its evidence."""
    observations = defaultdict(dict)
    last_by_document = {}
    titles = {}
    identified = []
    withdrawn = defaultdict(set)
    cutoff = re.escape(dated(day, 'point'))
    actor = re.escape(sources.issuer)
    cases = {name: re.compile(rf'截至{cutoff},(?:{actor}|发行人|本公司)(?:的)?'
                              rf'(?:“{re.escape(name)}”|《{re.escape(name)}》|{re.escape(name)})'
                              r'募集资金(?P<body>.+)') for name in issues}
    def relevant(line):
        return ('募集资金' in line or re.search(r'撤回|作废|撤销|不再有效',line)
                or TITLE.fullmatch(line) or OWNER.fullmatch(line) or OTHER_SECTION.fullmatch(line))
    for line, refs, owner in material_lines(sources, day, relevant, bank_tables=False):
        source = section_key(refs[0])
        if OWNER.fullmatch(line) or OTHER_SECTION.fullmatch(line):
            last_by_document.pop(source, None)
            titles.pop(source, None)
            continue
        if title := TITLE.fullmatch(line):
            titles[source] = (title[1], refs[0])
            last_by_document.pop(source,None)
            continue
        if notice := report_withdrawal(line,sources.issuer,cutoff,issues):
            kind, name, title, fields = notice
            if kind == 'relative' and source in last_by_document:
                for key in last_by_document.pop(source):
                    for field in fields:
                        withdrawn[key,field].update(refs)
            elif kind == 'identified':
                identified.append((name,title,fields,refs))
            continue
        if UNRELIABLE.search(line) or re.search(r'拟|计划|预计|可能|假设|未经核实|不代表', line):
            continue
        previous = last_by_document.pop(source, [])
        for name, pattern in cases.items():
            match = pattern.fullmatch(line)
            if match and (owner or line.startswith('截至' + dated(day, 'point') + ',' + sources.issuer)):
                clauses = re.split(r'[,;。](?!\d{3}(?:[.,]|\D|$))', match['body'].rstrip('。.'))
                fields = {field: {s for s in clauses if predicate.fullmatch(s)} for field, predicate in FIELDS.items()}
                title, title_ref = titles.get(source,(None,None))
                key = (name,source,refs[0],title)
                last_by_document[source] = [k for k in previous if k[0] == name] + [key]
                observations[name][key] = (fields, set(refs) | set(owner) | ({title_ref} if title_ref else set()))
    for name,title,fields,refs in identified:
        for key in observations[name]:
            # An independently named bank or auditor confirmation is distinct from a use statement.
            if title == key[3] or title is None and key[3] and re.search(REPORT,key[3]):
                for field in fields:
                    withdrawn[key,field].update(refs)
    result = defaultdict(list)
    for name, records in observations.items():
        for key,(fields,proof) in records.items():
            invalid = [field for field in fields if (key,field) in withdrawn]
            for field in invalid:
                proof.update(withdrawn[key,field])
            result[name].append(({k:v for k,v in fields.items() if k not in invalid},proof,bool(invalid)))
    return result


def bind(builder, blocks):
    clauses = [(rule, compact(clause)) for rule in builder.knowledge
               for clause in re.split(r'[。；;\n]', rule['text'])]
    if any(MANDATE.search(clause) and DISABLED.search(clause) for _, clause in clauses):
        return
    rules = [rule for rule, clause in clauses if MANDATE.search(clause)]
    if not rules:
        return
    window = reporting_window(builder, blocks)
    if not window:
        return
    (_, old, end, _), term_refs = window
    sources = builder.facts.component_shares
    aliases = set()
    actors, _ = bonds.issuer_definitions(sources, aliases)
    sites = []
    for block, event, issue_day, heads in bonds.named_issue_statements(sources, actors):
        paragraph = compact(block['text'])
        following = event.re.search(paragraph, event.end())
        description = paragraph[event.end():following.start() if following else len(paragraph)]
        if issue_day > old or not ACTUAL.search(description):
            continue
        if not any(USE_SECTION.search(compact(sources.blocks[int(ref.rsplit('/',1)[1])]['text'])) for ref in heads):
            continue
        name = bonds.instrument_key(event['instrument'])
        sites.append((block, name, heads | aliases))
    if not sites:
        return
    records = current_reports(sources, end, {name for _, name, _ in sites})
    for block, name, refs in sites:
        proofs = records.get(name, ())
        refs = set(refs) | set(term_refs) | {sources.para(block['index'])}
        fields = defaultdict(set)
        for declarations, locations, _ in proofs:
            refs.update(locations)
            for field, statements in declarations.items():
                fields[field].update(statements)
        text = f'原稿对“{name}”募集资金用途的记载属于原稿时点。'
        text += f'截至{dated(end,"point")}，'
        if any(invalid for _,_,invalid in proofs):
            text += '材料中的用款说明有撤回或更正，涉及部分按有效凭据重新核对。'
        known = [next(iter(fields[field])) for field in FIELDS if len(fields[field]) == 1]
        if known:
            text += '本次材料载明该债券募集资金' + '，'.join(known) + '。'
        for field in FIELDS:
            if len(fields[field]) > 1:
                text += field + '在材料中不一致，分别记载为“' + '”和“'.join(sorted(fields[field])) + '”。'
        missing = [field for field in FIELDS if len(fields[field]) != 1]
        gap = bool(missing)
        if gap:
            text += '、'.join(missing) + '待核实，需逐券核对专户流水、使用凭证和用途变更记录。'
        location = f'docx/p/{block["index"]}'
        sisters = [op['new'] for op in builder.operations if op['location'] == location and op['kind'] == 'insert_after']
        existing = attached_disclosure(sources, sisters, block, text)
        anchor = existing or block
        refs.add(sources.para(anchor['index']))
        extra = dict(row_label=name, period=end, disclosed_gap=gap)
        if gap:
            extra['gap_summary'] = text
        builder.add('unchanged' if existing else 'ready', 'prior_bond_proceeds', f'docx/p/{anchor["index"]}',
                    anchor['text'], 'actual_use_of_prior_bond_proceeds', refs=sorted(refs), rules=rules,
                    new=text, op='insert_after', extra=extra)
