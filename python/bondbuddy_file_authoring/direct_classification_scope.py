"""Scope a note's classification policies to their chapter, named account and physical table."""
import re
from .direct_component_note import NUMBERED, other_subject, require
from .direct_note_schedule_rollforward import header_basis_safe
from .direct_note_table_declarations import qualified
from .direct_source_facts import DATE, NOTE_CHAPTER, NOTE_ITEM, compact, label_key, periods

PREFIX=r'附注|说明|计量政策|披露范围|披露口径|计量口径|编制口径|口径说明'
POLICY_PREFIX=re.compile(r'^(?:(?:'+PREFIX+r')[:.]?)*')
AREA=re.compile(r'^(?:本章|本节|本附注|本报告|以下|下列|上述|本次|本份)')
TABLE=re.compile(r'(?:各(?:项|类)?|所有|全部)?(?:分类(?:表)?|明细(?:表)?|分项(?:表)?|各表|报表|项目)')
GENERIC=re.compile(r'^(?:(?:本章|本节|本附注|本报告|以下|下列|上述|本次|本份|的|中|所列|列示的|各项|各类|全部|所有|各|有关|所附|及其))*$')
MEASURE=r'(?:公允价值|评估(?:价值|值|价|口径)|折现值|预算金额|合同总额|资金计划|逐宗|单宗|土地面积)'
DENIED_MEASURE=re.compile(r'(?:不是|并非|不代表|不反映|不得|无需|未|不)(?:再)?(?:按照|按|以|采用|使用|采取|适用|依据|以此)?'+MEASURE+
                          r'(?:进行)?(?:计量|列示|计算|核算|填列|口径)?')
UNDONE_EXCLUSION=re.compile(r'(?:并非|并不|不是|不能|无法|不得|未能|尚未|未|是否|若|假如|可能)'
                            r'(?:认定|断定|证实|证明|确定|确认|说明|排除|保证|要求)?[“「"]?$')
DENIED_BOOK_BASIS=re.compile(r'(?:不代表|不反映|不对应|不构成|不属于|不等(?:同)?于|不能代表|无法反映|'
                             r'不是|并非|而非|不按(?:照)?|未按(?:照)?|不采用|不使用|不以)'
                             r'(?:该(?:项|类)|本(?:项|类|期)|期末|期初|年末|实际|会计|财务报表)?'
                             r'(?:账面(?:余额|价值|金额|净值|净额)|摊余成本)')
PROHIBITION=re.compile(r'(?:不得|不能|不可|禁止|无法|不应|不作为|不用于|不适用于|不支持|不具备).{0,30}'
                       r'(?:定期|认定|确定|核实|验证|确认|报告期|对应期间|时点|归属|依据|用途|使用)')
STANDARD_ACCOUNTS={'存货','无形资产','其他应付款','长期应付款','专项应付款'}
GENERAL_NOTE=re.compile(r'^(?:下列|以下)(?:财务报表)?项目附注(?:中|内)?[,，]?')
OPEN=re.compile(r'期初|年初|上年(?:年)?末')
CLOSE=re.compile(r'期末|年末|截止|截至')


def applies(line,topic,subheading):
    head=POLICY_PREFIX.sub('',line,count=1)
    if not AREA.match(head):
        return bool(topic and head.startswith(topic) and TABLE.search(head[len(topic):]))
    target=TABLE.search(head)
    # A generic definition for primary-statement line items belongs to the existing note
    # calendar reader. A separate declaration for the classification itself takes precedence.
    if not target:
        return bool(re.match(r'^(?:本章|本节|本附注|本报告).{0,8}(?:仅|只|采用|均为|不得|不使用)',head))
    owner=head[:target.start()]
    if GENERIC.fullmatch(owner):
        return True
    if topic and topic in owner or subheading and subheading in owner:
        return True
    return False


def policy_groups(line,accounts):
    """Keep a following prohibition with its subject until another explicit subject is printed."""
    groups=[]
    prefixes=tuple(name+suffix for name in accounts if name for suffix in ('分类','明细','的分类','的明细'))
    for clause in re.split(r'[。,;]',line):
        if not clause:
            continue
        head=POLICY_PREFIX.sub('',clause,count=1)
        if not groups or AREA.match(head) or head.startswith(prefixes):
            groups.append(clause)
        else:
            groups[-1]+=','+clause
    return groups


def scoped_authority_blocks(blocks,topic):
    """Keep general authority declarations and remove only policies explicitly naming a different account."""
    accounts={label_key(tag[2]) for b in blocks if (tag:=NOTE_ITEM.match(compact(b.get('text'))))}
    # A note can name a different standard account even when it contains no table for that account.
    accounts.update(STANDARD_ACCOUNTS)
    related={topic,'专项应付款'} if topic=='长期应付款' else {topic}
    filtered=[]
    for block in blocks:
        line=compact(block.get('text'))
        if not ('分类' in line or '明细表' in line):
            filtered.append(block)
            continue
        parts=policy_groups(line,accounts);kept=[]
        for part in parts:
            head=AREA.sub('',POLICY_PREFIX.sub('',part,count=1),count=1)
            named=re.match(r'^([\u3400-\u9fff]{2,25}?)(?:的)?(?:分类(?:表)?|明细表)',head)
            if named and named[1] in accounts-related:
                continue
            kept.append(part)
        filtered.append(block if len(parts)==len(kept) else {**block,'text':'。'.join(kept)})
    return filtered


def different_basis(line, *, measurement_only=False):
    """An explicit exclusion of fair value can support book amounts only when that exclusion stands."""
    for clause in re.split(r'[。,，;；]',line):
        def drop_excluded(match):
            return match[0] if UNDONE_EXCLUSION.search(clause[:match.start()]) else ''
        remaining=DENIED_MEASURE.sub(drop_excluded,clause)
        if (re.search(MEASURE,remaining) or DENIED_BOOK_BASIS.search(remaining)
                or not measurement_only and PROHIBITION.search(remaining)):
            return True
    return False


def validate(line,issuer,day):
    require(not different_basis(line) and not qualified(line))
    require(not other_subject(line,issuer) and header_basis_safe([[line]],issuer,'consolidated'))
    for clause in re.split(r'[。,;]',line):
        stamps=list(DATE.finditer(clause))
        if not stamps:
            continue
        previous=0
        for stamp in stamps:
            axis=clause[previous:stamp.start()]
            dates=periods(stamp[0])
            if not dates and GENERAL_NOTE.match(line) and re.search(r'[“"]?期末[”"]?(?:是指|指|为)',axis):
                # An impossible generic reporting definition cannot itself date the classifications.
                # The caller must still reconcile the independently signed opening and closing axes.
                continue
            require(len(dates)==1)
            actual,kind,_=dates[0]
            opening=bool(OPEN.search(axis) and not CLOSE.search(OPEN.sub('',axis)))
            allowed={str(int(day[:4])-1)+'-12-31',day[:4]+'-01-01'} if opening else {day}
            require(kind=='point' and actual in allowed)
            previous=stamp.end()


def governing_declarations(blocks,table_index):
    """Find declarations at cover, chapter and item scope for this physical classification."""
    cover=[];chapter=[];item=[];active=cover;topic=subheading=''
    for b in blocks:
        if b['index']==table_index:
            require('rows' in b)
            break
        line=compact(b.get('text'))
        if NOTE_CHAPTER.match(line):
            chapter=[];item=[];active=chapter;topic=subheading=''
        elif tag:=NOTE_ITEM.match(line):
            item=[];active=item;topic=label_key(tag[2]);subheading=''
        elif NUMBERED.match(line):
            subheading=label_key(line)
        elif line:
            active.append((b['index'],line))
    else:
        require(False)
    for index,line in (*cover,*chapter,*item):
        for group in policy_groups(line,STANDARD_ACCOUNTS|{topic,subheading}):
            if applies(group,topic,subheading):
                yield index,group


def classification_scope_refs(blocks,table_index,issuer,day):
    refs=set()
    for index,line in governing_declarations(blocks,table_index):
        validate(line,issuer,day)
        refs.add(index)
    return refs


def balance_table_authority(blocks,table,issuer,day,scale):
    """Recheck the declarations governing both dated columns at this physical balance table."""
    from .direct_note_table_declarations import attached_declaration_lines,verified_marker_meanings
    refs=classification_scope_refs(blocks,table['index'],issuer,day)
    attached=attached_declaration_lines(blocks,[table],issuer,balance_columns=True)
    for line in attached.values():
        validate(line,issuer,day)
    meanings=[verified_marker_meanings(attached,issuer,day,'point',scale,balance_column=axis)
              for axis in ('closing','opening')]
    return refs|set(attached),meanings


def carrying_basis_refs(blocks,table,attached):
    """A source can disavow its date and still support a printed book amount, or disavow the measure itself."""
    declarations=[*governing_declarations(blocks,table['index']),*attached.items()]
    lines=[*(line for _,line in declarations),*(compact(cell) for cell in table['rows'][0])]
    require(not any(different_basis(line,measurement_only=True) for line in lines))
    return {index for index,_ in declarations}
