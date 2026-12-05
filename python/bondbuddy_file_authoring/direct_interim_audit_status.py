"""Disclose the issuer's current interim statement source and independently evidenced assurance statuses."""
import calendar
import re
from collections import defaultdict
from datetime import date
from urllib.parse import unquote

from .direct_component_note import SUBJECT, cover_refs
from .direct_narrative_subjects import enclosing_entity
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import checked_path, compact, label_key, periods


FINANCE = re.compile(r'第[一二三四五六七八九十\d]+[章节](?:发行人)?(?:主要)?财务(?:会计信息|情况|信息)')
SECTION = re.compile(r'^第[一二三四五六七八九十\d]+[章节]')
BASIS = re.compile(r'(?:发行人)?财务(?:报告|报表)(?:的)?(?:编制(?:及|和|与)?审计|审计)(?:情况|说明)?')
AUDIT_SUBHEAD = re.compile(r'(?:财务(?:报表|报告))?(?:的)?审计(?:及审阅)?(?:情况|说明)')
SOURCE = re.compile(r'财务(?:数据|会计信息|报表).{0,14}(?:来源于|取自|引自|来自|依据)')
HISTORY = re.compile(r'审计报告|审计意见|未经审计|经审计|出具.{0,30}意见')
REPORT = r'(?:合并及母公司)?(?:财务报表|财务报告|会计报表)'
STATUS = re.compile(r'(未经|尚未经|未曾|尚未|未|已经|已(?:经)?|经)(审计|审阅)')
FIRM = r'[\u3400-\u9fffA-Za-z0-9]{2,30}会计师事务所(?:\([^()]{2,15}\))?'
ASSERTION = re.compile(r'(?:' + STATUS.pattern + r'|(?:已由|已经由|业经|已经|经)' + FIRM
                       + r'(?:进行|实施)?(?:审计|审阅))')
CONNECT = re.compile(r'(?:(?:,|、)(?:但|并|且)?|并且|并|且|但|及)')
KINDS = ('审计', '审阅')


class AssertionContext:
    def __init__(self,issuer,start,end):
        self.issuer,self.start,self.end=issuer,start,end
        self.constraints={}
        self.witness={}

    def observe(self,line,ref):
        owner=SUBJECT.search(line)
        if owner:
            self.constraints['subject']=owner[1].rstrip('。')==self.issuer
            self.witness['subject']=ref
        if re.search(r'(?:本期|当期|本报告期|本栏)[”"]?(?:是|为|指)|本栏.{0,6}(?:属于|为)上[年期]',line):
            stamps=periods(line)
            self.constraints['period']=len(stamps)==1 and report_period(stamps[0][2],self.start,self.end)
            self.witness['period']=ref
        if re.search(r'母公司(?:单体)?口径|单体口径|担保人(?:的)?财务(?:资料|情况|报表)|子公司财务资料',line):
            self.constraints['scope']=False
        if re.search(r'示范格式|示例|范本|样本|模板|模拟|备考|附录|^附件[:：]',line):
            self.constraints['actual']=False
        return all(self.constraints.values())


def audit_section(blocks, issuer, previous):
    """Keep annual opinions and the former interim declaration together, inside the issuer's finance chapter."""
    finance = active = False
    source = last = None
    positions = []
    matches = []
    for block in blocks:
        if block.get('toc_entry'):
            continue
        line = compact(block.get('text'))
        is_source = (active and SOURCE.search(line) and HISTORY.search(line) and
                     ('发行人' in line or issuer in line or '本公司' in line) and
                     previous in {day for day, _, _ in periods(line)} and
                     not re.search('担保人|备考|子公司|模拟', line))
        if is_source:
            source = last = block
            continue
        if source:
            prior_statement = (previous in {d for d, _, _ in periods(line)} or
                               re.search('会计师事务所|出具.{0,30}意见', line))
            if (prior_statement and HISTORY.search(line) and not block.get('heading_level')
                    and not re.search('担保人|备考', line) and not SOURCE.search(line)
                    and not SECTION.match(line) and not BASIS.fullmatch(label_key(line))):
                last = block
                continue
            matches.append((source, last, [*positions, source['index'], last['index']]))
            source = last = None
        if SECTION.match(line):
            finance = bool(FINANCE.fullmatch(line))
            active = False
            positions = [block['index']]
        elif finance and BASIS.fullmatch(label_key(line)):
            active = True
            positions = [positions[0], block['index']]
        elif active and AUDIT_SUBHEAD.fullmatch(label_key(line)):
            positions.append(block['index'])
        elif active and (block.get('heading_level') is not None or
                         re.match(r'^(?:\([一二三四五六七八九十\d]+\)|[一二三四五六七八九十]+[、.])', line)):
            active = False
    if source:
        matches.append((source, last, [*positions, source['index'], last['index']]))
    return matches[0] if len(matches) == 1 else None


def current_window(builder):
    requested = builder.data['target'].get('details', {}).get('target_reporting_periods', ())
    if not requested:
        return None
    end = max((p.get('end') or '' for p in requested), default='')
    starts = {p.get('start') for p in requested if p.get('end') == end and p.get('period_kind') == 'interim'}
    previous = {old for (_, old), new in builder.pairs.items() if new == end and old < end}
    if len(starts) != 1 or len(previous) != 1:
        return None
    try:
        start, stop = date.fromisoformat(starts.pop() or ''), date.fromisoformat(end)
    except ValueError:
        return None
    if start > stop:
        return None
    return previous.pop(), end, start, stop


def report_period(token, start, end):
    """A monthly or point-in-time title alone cannot date a year-to-date income and cash-flow report."""
    return bool(start.month == start.day == 1 and
                re.fullmatch(r'\d{4}年1[-至—–~～]\d{1,2}月', token) and periods(token)[0][0] == end)


def closed_source_prefix(raw, issuer, previous):
    """Keep the original annual source wording when the complete interim clause closes the list."""
    interim = re.search(r'(?<!\d)\d{4}\s*年\s*1\s*[-至—–~～－]\s*\d{1,2}\s*月', raw)
    if not interim or [d for d,k,_ in periods(interim[0]) if k=='flow'] != [previous]:
        return None
    owners = r'(?:发行人|本公司|' + re.escape(issuer) + r')'
    annual = r'\d{4}年度(?:(?:、|,|和|及|以及)\d{4}年度)*'
    head = (r'(?:本募集说明书|本节)(?:中)?的?财务(?:数据|会计信息)(?:均)?(?:来源于|取自|引自|来自)'
            + owners + annual + r'(?:经审计|已审计)的财务(?:报告|报表)(?:以及|及|和|、)')
    tail = r'(?:经审计|未经审计|已审阅|未经审阅)的财务(?:报告|报表)[。.]?'
    if (re.fullmatch(head,compact(raw[:interim.start()])) and
            re.fullmatch(tail,compact(raw[interim.end():]))):
        return raw[:interim.start()]
    return None


def status_assertions(raw, issuer, start, end, *, local):
    """Read complete positive or negative assertions. A dated amount, future engagement or opinion title is insufficient."""
    for sentence in re.split(r'[。；;！？!?]', compact(raw)):
        if not sentence:
            continue
        dated = periods(sentence)
        if dated and (len(dated) != 1 or not report_period(dated[0][2], start, end)):
            continue
        # The report cover binds shorthand only in the issuer's own report and introductory sections.
        owner = '(?:' + re.escape(issuer) + r'|发行人|本公司|本集团)?' if local else re.escape(issuer)
        window = re.escape(dated[0][2]) if dated else r'(?:本报告期|本期|当期|本)' if local else None
        if not window:
            continue
        subject = owner + window + r'(?:的)?' + REPORT
        if m := re.fullmatch(r'(?:我们|本所)(审计|审阅)了' + subject, sentence):
            yield m[1], True
            continue
        head = re.match(subject, sentence)
        if not head:
            continue
        predicate = sentence[head.end():]
        if re.search('拟|委托|预计|正在|是否|计划|安排|可能|启动|应当|约定|尚待|将由', predicate):
            continue
        terms = CONNECT.split(predicate)
        if not all(ASSERTION.fullmatch(term) for term in terms):
            continue
        for term in terms:
            name = next(k for k in KINDS if term.endswith(k))
            yield name, '未' not in term[:3]


def statement_evidence(builder, end):
    """Only dated physical facts from an issuer primary statement can establish the current statement source."""
    facts = builder.facts
    sheets = {}
    refs = set()
    for topic in ('balance', 'income', 'cashflow'):
        for fact in facts.by_topic.get(topic, ()):
            if (not fact.get('issuer_statement_evidence') or '#xlsx/' not in fact['source']
                    or not facts.bound(fact, fact['scope'], end, 'point' if topic == 'balance' else 'flow')):
                continue
            rel, tab, cell = fact['source'].rsplit('/', 2)
            key = rel.removesuffix('#xlsx'), tab
            row = int(re.search(r'\d+$', cell)[0])
            first = sheets.get(key)
            if first is None or row < first[0]:
                sheets[key] = row,fact['scope']
                refs.update([fact['source'], *fact['issuer_statement_evidence']])
    return refs, sheets


def sheet_declarations(sources, sheets, start, end):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
    by_file = defaultdict(list)
    for (rel, tab), (first, scope) in sheets.items():
        by_file[rel].append((tab, first, scope))
    material = {m['path']:m for m in sources.data['materials']}
    for rel, tables in by_file.items():
        path = checked_path(sources.root, rel, material[rel]['sha256'])
        book = load_workbook(path, data_only=True, read_only=True)
        try:
            for tab, first, scope in tables:
                sheet = book[unquote(tab)]
                context=AssertionContext(sources.issuer,start,end)
                for r, row in enumerate(sheet.iter_rows(max_row=first-1, values_only=True), 1):
                    for c,text in enumerate(row,1):
                        if isinstance(text,str):
                            context.observe(compact(text),f'{rel}#xlsx/{tab}/{get_column_letter(c)}{r}')
                    if not all(context.constraints.values()):
                        continue
                    for c, text in enumerate(row, 1):
                        ref = f'{rel}#xlsx/{tab}/{get_column_letter(c)}{r}'
                        if {day for day, _, _ in periods(text)} == {end}:
                            yield None, None, (ref,), scope
                        if isinstance(text, str) and any(k in text for k in KINDS):
                            for name, state in status_assertions(text, sources.issuer, start, end, local=True):
                                yield name,state,(ref,*context.witness.values()),scope
        finally:
            book.close()


def note_declarations(sources, start, end):
    cover_evidence = set()
    assertions = []
    for rel, blocks in sources.notes:
        cover = cover_refs(blocks, sources.issuer, end)
        if cover and not any(report_period(token, start, end) for b in blocks if b['index'] in cover
                             for _, _, token in periods(b.get('text'))):
            cover = []
        cover_evidence.update(f'{rel}#docx/p/{i}' for i in cover)
        # A standalone professional report needs both a report title and an explicitly named, dated engagement.
        report_titles = {b['index']:match[1] for b in blocks[:12]
                         if (match:=re.fullmatch(r'(?:独立)?(审计|审阅)报告',compact(b.get('text'))))}
        if not (cover or report_titles):
            continue
        local = bool(cover)
        context=AssertionContext(sources.issuer,start,end)
        sections=[]
        for block in blocks:
            if 'rows' in block or block.get('toc_entry'):
                continue
            line = compact(block.get('text'))
            ref=f'{rel}#docx/p/{block["index"]}'
            section=enclosing_entity(block,sections)
            applies=context.observe(line,ref)
            if re.match(r'^[一二三四五六七八九十]+[、.]', line):
                local = bool(cover) and label_key(line) in (
                    '财务报表的编制基础','财务报表编制基础','编制基础','审计情况','审阅情况','审计及审阅情况')
            if not applies or section and section['name']!=sources.issuer or not any(k in line for k in KINDS):
                continue
            for name, state in status_assertions(line, sources.issuer, start, end, local=local):
                if not cover and (set(report_titles.values())!={name} or block['index']<=min(report_titles)):
                    continue
                refs = [ref,*context.witness.values()]
                refs.extend(f'{rel}#docx/p/{i}' for i in report_titles)
                assertions.append((name, state, refs))
    return cover_evidence, assertions


def bind(builder, blocks):
    rules = [r for r in builder.knowledge if re.search('审计意见|不推定中期已经审计|中期依据对应报表与附注', r['text'])]
    window = current_window(builder)
    if not rules or not window:
        return
    previous, end, start, stop = window
    sources = builder.facts.component_shares
    site = audit_section(blocks, sources.issuer, previous)
    if not site:
        return
    source, anchor, positions = site
    refs, sheets = statement_evidence(builder, end)
    if not sheets:
        return
    note_refs, claims = note_declarations(sources, start, end)
    refs.update(note_refs)
    observed = defaultdict(set)
    for kind, state, claim_refs in claims:
        observed[kind].add(state)
        refs.update(claim_refs)
    by_scope=defaultdict(lambda:defaultdict(set))
    for kind,state,witness,scope in sheet_declarations(sources,sheets,start,end):
        if kind:
            by_scope[kind][scope].add(state)
        refs.update(witness)
    needed={s for _,s in sheets.values()}
    partial=[]
    for kind,scoped in by_scope.items():
        if needed<=scoped.keys() and 'consolidated' in needed or observed[kind]:
            observed[kind].update(v for values in scoped.values() for v in values)
        else:
            for scope,values in scoped.items():
                if len(values)==1:
                    suffix=('已' if True in values else '未经')+kind
                    partial.append(('母公司' if scope=='parent' else '合并')+'财务报表'+suffix)
    if start.day == 1 and start.year == stop.year and stop.day == calendar.monthrange(stop.year,stop.month)[1]:
        period = f'{stop.year}年{start.month}-{stop.month}月'
    else:
        period = f'{start.isoformat()}至{end}'
    basis = '财务报表及同期财务报表附注' if note_refs else '财务报表'
    current_source = f'发行人{period}财务数据取自发行人本期{basis}。'
    states, gaps = [], []
    for kind in KINDS:
        values = observed[kind]
        if len(values) == 1:
            states.append(('已' if True in values else '未经') + kind)
        else:
            gap = ('材料表述不一致，' if values else '') + kind + '状态待核实'
            states.append(gap)
            gaps.append(gap)
    assurance = '该期财务报表' + '，'.join(states) + '。'
    if partial:
        assurance += '按已核实的报表范围，'+'，'.join(partial)+'。'
    text = current_source + assurance
    location = f'docx/p/{anchor["index"]}'
    siblings = [op['new'] for op in builder.operations if op['location'] == location and op['kind'] == 'insert_after']
    existing = attached_disclosure(sources, siblings, anchor, text)
    at = existing or anchor
    refs.update(sources.para(i) for i in [*positions, at['index']])
    refs.add('input.json#target/details/target_reporting_periods')
    extra = dict(row_label='interim_financial_report_status', period=end, disclosed_gap=bool(gaps))
    if gaps:
        extra['gap_summary'] = f'发行人{period}财务报表' + '，'.join(gaps) + '。'
    prefix = closed_source_prefix(source['text'], sources.issuer, previous)
    if prefix is not None:
        # A previous edit may already have printed the signed interim disclosure
        # beside the history. Refer to it once instead of repeating its source and assurance.
        current = prefix + period + basis + '。' + assurance
        printed = existing or attached_disclosure(sources,siblings,anchor,current)
        if printed:
            refs.add(sources.para(printed['index']))
            extra['printed_interim_source'] = [f'docx/p/{printed["index"]}',printed['text']]
            current = prefix + '下文所述的' + period + '财务资料。'
        kind = 'closed_interim_report_source'
        builder.add('ready','interim_financial_report_status',f'docx/p/{source["index"]}',source['text'],
                    kind,refs=sorted(refs),rules=rules,new=current,extra=extra)
        builder.operations[-1].update(host_authorized=True,field_binding=dict(kind=kind,old=source['text'],new=current))
        return
    builder.add('unchanged' if existing else 'ready', 'interim_financial_report_status',
                f'docx/p/{at["index"]}', at['text'], 'interim_financial_report_status',
                refs=sorted(refs), rules=rules, new=text, op='insert_after', extra=extra)
