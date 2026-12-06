"""Reconcile transaction documents cited by a historical private-bond prospectus during a financial update."""
from collections import defaultdict
from dataclasses import dataclass
import re

from .direct_source_facts import checked_path, compact, word_content


@dataclass(frozen=True)
class Check:
    name: str
    knowledge: str
    clause: str
    question: str
    roles: frozenset


ISSUANCE_RULE=r'核对本期决议、挂牌条件确认意见、发行条款'
CHECKS=(
    Check('发行决议',ISSUANCE_RULE,
          r'(?:发行人(?:的)?股东(?:会|大会)?|股东(?:会|大会)).{0,70}(?:决议|决定).{0,24}(?:同意|通过|批准)|'
          r'(?:经|根据)发行人(?:的)?股东(?:会|大会)?(?:的)?(?:决议|决定)',
          '请核对原稿所引发行人股东关于债券发行的决议，确认其批准事项、额度及适用期限覆盖本次发行。',
          frozenset(('resolutions','issuancePlan'))),
    Check('用途批复',r'私募用途.{0,60}披露内部决策权限',
          r'募集资金.{0,65}股东(?:会)?(?:批复|决议|决定).{0,48}(?:用途|使用)|'
          r'股东(?:会)?(?:批复|决议|决定).{0,48}募集资金(?:用途|使用)',
          '请核对原稿所引股东批复中的募集资金用途及其适用范围，并与本次披露的使用计划核对。',
          frozenset(('resolutions','fundUse'))),
    Check('担保函',r'有增信核对合同、担保主体、范围、期限和履行方式',
          r'(?:已(?:经)?|为本[次期]债券|就本[次期]债券)?(?:出具|签署)(?:了|的)?[^。；]{0,32}(?:担保函|保证函)',
          '请核对原稿所引担保函及其适用债券，确认保证人、保证范围、期限和履行方式适用于本次发行。',
          frozenset(('guarantee',))),
    Check('挂牌条件确认',ISSUANCE_RULE,
          r'(?:证券交易所|交易所|上交所).{0,40}(?:出具|确认).{0,90}(?:无异议|挂牌条件确认意见)|'
          r'(?:取得|收到).{0,24}(?:交易所|上交所).{0,50}(?:无异议|挂牌条件确认意见)',
          '请核对原稿所引交易所的无异议函或挂牌条件确认意见，确认文件对应的发行事项、适用额度及有效期。',
          frozenset(('issuancePlan',))),
)
FINANCIAL={'audit','financial','interimFinancial','notes','accountDetails'}
ISSUE=re.compile(r'本[次期](?:公司)?债券|本次(?:非公开)?发行|发行人.{0,12}发行(?:不超过.{0,35})?.{0,10}公司债券')
DECISION_HEADING=re.compile(r'本[次期]债券.{0,12}(?:批准|核准|决策|发行程序)')
OTHER=re.compile(r'上期|前次|其他(?:债券|融资|项目)|另[一行]项?|子公司(?:的)?股东|关联方(?:的)?股东|'
                 r'(?:关联(?:方|企业)|子公司)(?:的)?(?:贷款|债务|融资)|(?:同意|批准)(?:上年度|本年度|年度)?(?:利润分配|增资|减资)')
UNCONFIRMED=re.compile(r'(?:尚未|未能|未曾|未|拟|将)[^。；,]{0,16}(?:取得|出具|收到|签署|通过|批准)|'
                       r'(?:若|如)(?:以后|将来|未来|今后)|并未(?:同意|出具|批准)')
INACTIVE_RULE=re.compile(r'(?:无须|无需|不(?:要求|需要|应当|应|必|再)?)(?:.{0,6})核对|不适用|已(?:废止|失效|撤销)')
NAME=re.compile(r'本[期次](?:公司)?债券(?:全称|名称)(?:为|是|:)?《([^《》]{8,100})》')
CURRENT=re.compile(r'(?:有效期|效力|适用范围)(?:继续)?(?:覆盖|适用于)本[次期](?:债券)?发行')
QUALIFIED=re.compile(r'失效|过期|撤销|撤回|作废|尚待|另行审批|不适用|未覆盖|未批准|'
                     r'拟(?:批准|同意|签署|出具)|草案|仅供参考|如获批准|不予(?:批准|受理)|已到期')
PRIMARY={
    '发行决议': (r'发行人股东(?:会|大会)?决议已(?:经)?(?:批准|同意)',('发行事项','额度')),
    '用途批复': (r'发行人股东(?:会|大会)?(?:批复|决议)已(?:经)?(?:批准|同意|确认)',('募集资金用途','使用计划')),
    '担保函': (r'(?:保证人|担保人)[^,。;]{2,36}(?:已出具|已签署)(?:担保函|保证函)',('保证范围','保证期限','履行方式')),
    '挂牌条件确认': (r'(?:证券交易所|上交所)已出具(?:挂牌条件确认意见|挂牌转让无异议函)',('挂牌','额度')),
}


def admitted_confirmations(root,materials,blocks,issuer):
    """Only explicit applicability of the named instrument can settle a cited document."""
    titles=defaultdict(set)
    for b in blocks:
        if not b.get('toc_entry'):
            for name in NAME.findall(compact(b.get('text',''))):
                if name.startswith(issuer) and '债券' in name and re.search(r'20\d\d年|第[一二三四五六七八九十\d]+期',name):
                    titles[name].add(b['index'])
    if len(titles)!=1:
        return {}
    title,indices=next(iter(titles.items()))
    found=defaultdict(set)
    for _,m in materials:
        eligible=[s for s in CHECKS if m.get('role') in s.roles|{'legal','other','corporate','issuerStatement'}]
        if not eligible or not m['path'].lower().endswith('.docx'):
            continue
        path=checked_path(root,m['path'],m['sha256'])
        paragraphs=[(b['index'],compact(b['text'])) for b in word_content(path) if b.get('text') and not b.get('toc_entry')]
        if any(QUALIFIED.search(line) or OTHER.search(line) for _,line in paragraphs):
            continue
        for i,line in paragraphs:
            if '《'+title+'》' not in line or not CURRENT.search(line):
                continue
            for spec in eligible:
                action,terms=PRIMARY[spec.name]
                if re.match(action,line) and all(term in line for term in terms):
                    found[spec].add(f"{m['path']}#docx/p/{i}")
    return {s:(sorted(refs),sorted(indices)) for s,refs in found.items()}


def bind(root,builder,blocks):
    data=builder.data
    target=data['target']
    if target.get('market')!='sse' or target.get('offering')!='private' or not any(a!=b for (_,a),b in builder.pairs.items()):
        return
    source=data['baseline_path']
    original=next((m for m in data['materials'] if m['path']==source),{})
    if original.get('source_information',{}).get('relation')!='same_issuer':
        return
    supplemental=[(i,m) for i,m in enumerate(data['materials']) if m['path']!=source]
    if not any(m.get('role') in FINANCIAL for _,m in supplemental):
        return
    rules={spec:[r for r in builder.knowledge if re.search(spec.knowledge,compact(r['text'])) and
                 not INACTIVE_RULE.search(compact(r['text']))] for spec in CHECKS}
    sites=defaultdict(list)
    heading=None
    for block in blocks:
        line=compact(block.get('text',''))
        if not line or block.get('toc_entry'):
            continue
        if len(line)<35 and not re.search('[。;]',line) and DECISION_HEADING.search(line):
            heading=block['index']
        recent_heading=heading is not None and 0<block['index']-heading<=2
        for clause in re.split(r'[。；;]',line):
            if not clause or OTHER.search(clause) or UNCONFIRMED.search(clause):
                continue
            for spec,authority in rules.items():
                if not authority or not re.search(spec.clause,clause):
                    continue
                if ISSUE.search(clause) or recent_heading or spec.name=='用途批复' and ISSUE.search(line):
                    sites[spec].append((block,heading if recent_heading else None))
    confirmations=admitted_confirmations(root,supplemental,blocks,builder.facts.issuer) if sites else {}
    for spec,matches in sites.items():
        anchor=matches[0][0]
        refs=[f'{source}#docx/p/{i}' for i in sorted({i for b,h in matches for i in (b['index'],h) if i is not None})]
        refs.extend(f'input.json#materials/{i}' for i,_ in supplemental)
        roles={m.get('role') for _,m in supplemental}
        # A registered legal or generic attachment may contain the underlying instrument.
        # Its presence alone cannot establish that the authorization covers this transaction.
        possible=bool(roles & (spec.roles|{'legal','other','corporate','issuerStatement'}))
        verified=spec in confirmations
        if verified:
            evidence,names=confirmations[spec]
            refs.extend(evidence)
            refs.extend(f'{source}#docx/p/{i}' for i in names)
        note='' if verified else ('已登记的材料可能涉及此项凭证。' if possible else '本次材料登记中未单列此项凭证。')+spec.question
        builder.add('unchanged','issuance_document_check',f"docx/p/{anchor['index']}",anchor['text'],
                    'cited_issuance_document_applicability',new=anchor['text'],refs=refs,rules=rules[spec],
                    extra=dict(row_label=spec.name,gap_summary=note,possible_attachment=possible,document_confirmed=verified))
