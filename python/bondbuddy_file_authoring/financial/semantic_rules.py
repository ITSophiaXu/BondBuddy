"""Versioned semantic data, never project or sample selection rules.

Basis: enterprise financial statement presentation distinguishes the reporting
entity, scope, gross amounts, valuation allowances, carrying values, flows and
components. Restrictions and maturity subsets do not change the whole-account
fact. Every rule includes a counterexample to its tempting overgeneralization.
"""
VERSION = 'financial-semantic-rules-v1'
PERIOD_VERSION = 'financial-period-binding-v1'
PERIOD_RULES = {
    'entity_identifier': {'pattern':r'^[^。；;\n:：]*(?:有限责任公司|股份有限公司|有限公司|股份公司|公司|(?i:Ltd\.?|Limited|Inc\.?|LLC|Corporation|Corp\.?|Plc))$',
        'basis':'A complete publisher-name line is an identifier, not financial vocabulary or a period declaration',
        'counterexample':'Scope labels 本公司/母公司/子公司 do not establish a legal reporting entity.'},
    'entity_role_aliases': {'values':('公司','本公司','母公司','子公司','参股公司','担保公司','发行人'),
        'basis':'These are grammatical roles rather than complete legal entity declarations',
        'counterexample':'A full declared entity name containing one of these words remains opaque.'},
    'event_actor': {'pattern':r'^(?:发行人|本公司|母公司|该公司|公司)',
        'basis':'A named reporting entity or explicit actor precedes the finite event predicate',
        'counterexample':'Words inside a legal entity name are not predicates; strip only an exact known actor prefix.'},
    'event_after': {'pattern':r'^\s*(?:[，,]?\s*)?(?:签发|出具|设立|成立|获批|批准|发行了|兑付了|签订|发布|改制|收购|更名)',
        'basis':'A finite corporate/legal event dates that event rather than a financial balance',
        'counterexample':'截至某日资产为某额 is a measurement date.'},
    'event_before': {'pattern':r'(?:签发日|出具日|成立日|设立日|批准日|签订日|发布日期|历史节点)(?:期)?(?:为|是|于|[:：])?\s*$',
        'basis':'An explicitly named event date retains its own historical identity',
        'counterexample':'A financial statement column date covers its own values.'},
    'data_before': {'pattern':r'(?:截至|截止|报告期(?:末)?(?:为)?)\s*$',
        'basis':'An explicit cutoff constrains the following financial measurement',
        'counterexample':'An event predicate cannot be rolled with the report cutoff.'},
    'series': {'pattern':r'分别',
        'basis':'An explicit ordered period list pairs with the corresponding ordered numeric series',
        'counterexample':'Several unrelated dates are not a period series.'},
}
REVIEW_VERSION = 'financial-independent-review-v1'
REVIEW_RULES = {
    'report_entity_title': {'pattern':r'^([^:：；;]*(?:有限责任公司|股份有限公司|有限公司|股份公司))(?=(?:\d{4}年[^:：；;]*?)?(?:合并|母公司)?(?:资产负债表|利润表|现金流量表|财务报表|财务报告|审计报告))',
        'basis':'A legal entity prefix on a report title identifies that table/report owner',
        'counterexample':'A counterparty mention in a sentence or a scope-only 母公司 caption does not identify a legal owner.'},
    'derived_clause': {'pattern':r'增加|减少|增长|下降|变动|差额',
        'basis':'Changes and differences are derived amounts with a comparison basis',
        'counterexample':'A changed amount is not a reported end balance.'},
    'reference_prefix': {'pattern':r'(?:发行人|本公司|合并|母公司)*',
        'basis':'Explicit owner and scope prefixes qualify an ordinary account citation',
        'counterexample':'An unknown business/category prefix is retained rather than stripped.'},
    'statement_equations': {
        'equations':(('资产总计',('负债合计','所有者权益合计')),
                     ('净利润',('归属于母公司所有者的净利润','少数股东损益')),
                     ('净利润',('持续经营净利润','终止经营净利润'))),
        'basis':'Financial statement presentation: accounting equation and mutually exclusive profit attribution/operation components',
        'counterexample':'Do not mix entity, scope, interval, measurement or restricted perimeters; missing components are unknown.'},
}
VOCABULARY = {
    'publisher_declaration': {'pattern':r'(?:编制单位|单位名称)[:：]([^\s:：；;\n]*(?:有限责任公司|股份有限公司|有限公司|股份公司|公司))', 'basis':'The financial statement names its reporting entity', 'counterexample':'A counterparty mention does not bind the publisher.'},
    'report_title': {'pattern':r'财务报表附注|财务报表|会计报表|财务报告|审计报告|半年度|年度|季度|\d{4}年', 'basis':'An issuer-prefixed report title identifies the reporting entity', 'counterexample':'A sentence mentioning the issuer and another entity does not.'},
    'supplement_caption': {'pattern':r'补充资料|补充信息|补充说明|净利润调节', 'basis':'Supplementary reconciliation has its own report role', 'counterexample':'A primary statement total is not an adjustment component.'},
    'caption_owner': {'pattern':r'发行人|本公司|合并|母公司', 'basis':'Owner references and consolidation scope are separate identity dimensions', 'counterexample':'Keep an unrecognized population qualifier.'},
    'caption_structure': {'pattern':r'明细|情况|构成|分类|按|的|表', 'basis':'Equivalent presentation words do not change the note population', 'counterexample':'账龄、性质、受限 and an unknown qualifier remain in the parent perimeter.'},
    'caption_unit': {'pattern':r'(?:金额单位|单位)[:：]?(?:人民币)?(?:亿元|万元|元)', 'basis':'Display unit is recorded separately', 'counterexample':'Do not remove the note population.'},
    'caption_number': {'pattern':r'^(?:表[零一二三四五六七八九十百\d]+(?:[-—][零一二三四五六七八九十百\d]+)*[:：.]?|(?:[一二三四五六七八九十百\d]+[、.]|\([一二三四五六七八九十百\d]+\))+)', 'basis':'Document-local enumeration is not a financial identity', 'counterexample':'Member names are not enumeration.'},
    'member_number': {'pattern':r'^(?:[一二三四五六七八九十百\d]+[、.]|\([一二三四五六七八九十百\d]+\))+', 'basis':'An ordinal prefix presents a named member; it does not rename the legal entity', 'counterexample':'A name containing an ordinal without a delimiter remains intact.'},
    'header_context': {'pattern':r'资产负债表|现金流量表|利润表|本期|本年|上期|上年|期初|期末|年初|金额|人民币|单位|万元|亿元|元|占比|比例|比重|公司|其中|%|倍', 'basis':'Existing parser period/scope/measure labels are not column members', 'counterexample':'An unrecognized region, counterparty or component remains unknown.'},
    'flow_component': {'pattern':r'营业收入|营业成本|收入|成本', 'basis':'An existing parsed revenue/cost concept labels the column measure', 'counterexample':'Do not remove an unknown business member.'},
    'analysis_caption': {'pattern':r'结构|主要财务|偿债能力', 'basis':'Financial analysis purpose', 'counterexample':'A note caption alone does not establish a whole-account value.'},
    'explicit_gross': {'pattern':r'账面余额', 'basis':'Explicit gross measurement', 'counterexample':'A balance-sheet end-balance header describes time.'},
    'unresolved_exclusion': {'pattern':r'不含|扣除|剔除', 'basis':'An exclusion needs its own perimeter', 'counterexample':'A whole-account total has no such exclusion.'},
    'subset_prefix': {'value':'其中', 'basis':'Nonexhaustive child row', 'counterexample':'A sibling sum must not add its child twice.'},
    'subtotal_token': {'value':'小计', 'basis':'Intermediate aggregation', 'counterexample':'A grand total has a different member perimeter.'},
    'total_labels': {'values':('合计','总计'), 'basis':'Table-local aggregation', 'counterexample':'An account total requires complete composition evidence.'},
    'named_entity': {'pattern':r'有限责任公司|有限公司|股份公司', 'basis':'Legal-form evidence of a named member', 'counterexample':'An accounting category alone is not a legal entity.'},
    'structural_column': {'pattern':r'行次|序号|附注|数量|面积', 'basis':'Nonmonetary structural or physical-dimension column', 'counterexample':'A period-labelled monetary column.'},
}
MEASURES = (
    ('allowance', r'坏账准备|减值准备', 'Valuation allowance is distinct from the asset', '账面余额 is not an allowance'),
    ('depreciation', r'累计折旧|累计摊销', 'Cumulative contra-account', '本期折旧费用 is a flow'),
    ('original_cost', r'账面原值|账面原价|原值|原价', 'Original cost precedes valuation adjustments', '账面价值 is not cost'),
    ('depreciated', r'账面净值|折旧后净值', 'Depreciated amount may still precede impairment', '账面价值 may deduct impairment'),
    ('carrying', r'账面价值|账面净额|净额', 'Carrying amount after valuation adjustments', '账面余额 can be gross'),
    ('gross', r'账面余额|(?<!净)余额', 'Gross balance before a separately reported allowance', '主表资产账面价值'),
    ('flow', r'发生额|本期金额|本年金额', 'Amount over a stated interval', '期末余额 is a point in time'),
)
LIMITS = (
    ('excluded_special', r'不含专项|扣除专项|剔除专项', 'Excluded special-purpose component', '含专项 is a different perimeter'),
    ('included_special', r'(?<!不)含专项', 'Explicitly inclusive component perimeter', 'No statement does not prove inclusion'),
    ('interest_bearing', r'有息', 'Interest-bearing subset', 'Whole-account payable includes other components'),
    ('restricted', r'受限|受到限制', 'Restricted asset perimeter', 'Unrestricted whole-account balance'),
    ('long_term_part', r'长期部分', 'Maturity component', '长期借款 is an account, not proof of a component'),
    ('current_due_part', r'一年内到期部分', 'Current maturity component', 'Noncurrent component'),
    ('top_members', r'前[零一二三四五六七八九十百\d]+大', 'Ranked subset is not exhaustive', 'All counterparties'),
)
ROLE_EQUIVALENCE = {
    'statement_balance_carrying': {
        'basis': 'A balance-sheet line is presented at its carrying amount; an end-balance header specifies time rather than a gross note column.',
        'counterexample': 'An explicit gross balance/allowance/carrying-value note retains its separate measures.'},
    'existing_composition_ratio': {
        'basis': 'A displayed structure percentage divides certified whole-account amounts of the same entity, scope and period.',
        'counterexample': 'Gross and net amounts, or restricted and unrestricted perimeters, cannot supply interchangeable inputs.'},
    'statement_to_analysis': {
        'basis': 'An unqualified whole-account analysis may cite the corresponding financial statement line.',
        'counterexample': 'A gross, restricted or member note must not cite the whole-account net value.'},
    'currency_conversion': {
        'basis': 'RMB display units are exact powers of ten; preserve source quantum and target precision.',
        'counterexample': 'A percentage cannot be compared to an RMB amount.'},
}
