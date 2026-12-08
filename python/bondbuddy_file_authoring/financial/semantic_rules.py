"""Versioned semantic data, never project or sample selection rules.

Basis: enterprise financial statement presentation distinguishes the reporting
entity, scope, gross amounts, valuation allowances, carrying values, flows and
components. Restrictions and maturity subsets do not change the whole-account
fact. Every rule includes a counterexample to its tempting overgeneralization.
"""
VERSION = 'financial-semantic-rules-v1'
STRUCTURE_VERSION='financial-source-structure-v1'
STATEMENT_ACCOUNTS={
    'balance':frozenset(('资产总计','负债合计','所有者权益合计','货币资金','交易性金融资产','应收账款','应收票据','预付款项','其他应收款',
        '存货','合同资产','其他流动资产','长期股权投资','其他权益工具投资','投资性房地产','固定资产','在建工程','无形资产','长期待摊费用',
        '其他非流动资产','使用权资产','开发支出','商誉','短期借款','应付票据','应付账款','预收款项','合同负债','应付职工薪酬','应交税费',
        '其他应付款','一年内到期的非流动负债','其他流动负债','长期借款','应付债券','长期应付款','租赁负债','预计负债','递延收益',
        '递延所得税资产','递延所得税负债','其他非流动负债','实收资本','资本公积','其他综合收益','专项储备','盈余公积','未分配利润',
        '流动资产合计','非流动资产合计','流动负债合计','非流动负债合计','归属于母公司所有者权益合计')),
    'income':frozenset(('营业收入','营业总收入','营业成本','营业总成本','税金及附加','销售费用','管理费用','财务费用','研发费用','其他收益',
        '投资收益','信用减值损失','资产减值损失','公允价值变动收益','营业利润','营业外收入','营业外支出','利润总额','所得税费用',
        '净利润','归属于母公司所有者的净利润','少数股东损益','其他综合收益的税后净额','综合收益总额')),
    'cash':frozenset(('经营活动产生的现金流量净额','投资活动产生的现金流量净额','筹资活动产生的现金流量净额','现金及现金等价物净增加额',
        '期初现金及现金等价物余额','期末现金及现金等价物余额')),
}
STRUCTURE_RULES={
    'row_outline':{'levels':((r'^([0-9]+(?:\.[0-9]+)+)[、.\s]+',None),(r'^[一二三四五六七八九十百]+[、.]',1),
        (r'^[（(][一二三四五六七八九十百]+[）)]',2),(r'^[0-9]+[、.]',3),(r'^[（(][0-9]+[）)]',4)),
        'basis':'Distinct enumeration styles and dotted outline depth provide row hierarchy only beneath an observed numbered parent.',
        'counterexample':'A standalone ordinal is presentation; an unnumbered peer is not a numbered parent, and a declared entity identifier remains opaque.'},
    'statement_rows':{'basis':'The enterprise standard primary statement formats assign these canonical accounts to a report role; used with identical headers and direct adjacency.',
        'counterexample':'An unknown member, note or another statement role cannot inherit a prior table caption.'},
    'continuation':{'pattern':r'^(?:续表|续)[:：]?|[（(]续(?:表)?[）)](?=$|[\s、，,]|单位)|续表(?=$|[\s、，,]|单位)',
        'basis':'An explicit continuation marker links adjacent parts of a logical table',
        'counterexample':'Two adjacent tables with different purposes must remain separate.'},
    'member_axis':{'pattern':r'主体|单位名称|公司名称|分部|地区|类别|性质|成员',
        'basis':'An explicit axis assigns named column members without using their spelling as a rule',
        'counterexample':'An unknown header under an unlabelled axis is not a whole-account value.'},
    'label_axis':{'pattern':r'^(?:项目|科目|指标|类别|名称)$',
        'basis':'A declared account/category column identifies the row label independently of its column order',
        'counterexample':'A sequence column is not an account name.'},
    'entity_axis':{'pattern':r'主体|单位名称|公司名称|企业名称|单位',
        'basis':'An explicitly named entity axis contributes a member identity',
        'counterexample':'The publisher declaration is not a row member.'},
    'dash':{'pattern':r'^[-—–－]+$',
        'basis':'An accounting dash is an explicit nonnumeric presentation state',
        'counterexample':'A dash or blank does not prove a numerical zero.'},
}
DISCLOSURE_RULES={
    'version':'financial-disclosure-rules-v1',
    'income':{'accounts':('投资收益','其他收益','营业外收入','营业外支出','销售费用','管理费用','财务费用','研发费用'),
        'chapter_purpose':'financial','note_types':('composition',),
        'requires_discussion_detail':False,
        'basis':'Financial analysis of a gain or expense uses the current complete component note when that note is available',
        'counterexample':'A financial statement total, an unrelated chapter, a restricted subset or an incomplete note does not authorize a new detail table.'},
    'balance':{'accounts':('应收账款','其他应收款','存货','固定资产','无形资产','货币资金','长期借款','长期应付款','应付账款'),
        'chapter_purpose':'financial','note_types':('composition',),
        'requires_discussion_detail':True,
        'basis':'An explicit composition/detail discussion in financial analysis requires the corresponding current note members',
        'counterexample':'A passing balance citation alone does not require copying every asset/liability note.'},
    'detail_pattern':r'明细|构成|分类|组成|结构|主要由',
    'note_types':{'ageing':{'pattern':r'账龄','basis':'Age buckets are a separate disclosure axis',
        'counterexample':'A nature composition discussion does not automatically request ageing.'},
        'composition':{'pattern':r'明细|构成|分类|组成|结构','basis':'Explicit component notes with a table total describe a bounded composition',
        'counterexample':'A statement total alone does not establish a component note.'}},
    'measure_labels':{'gross':'账面余额','carrying':'账面价值','flow':'发生额','cost':'原值',
                      'allowance':'减值准备','depreciation':'累计折旧','amortization':'累计摊销','depreciated':'账面净值'},
}
LOCATOR_RULES={
    'version':'financial-prose-locator-v1','minimum_similarity':.18,'tie_margin':.08,'relative_window':.6,
    'purposes':(('risk',r'风险'),('summary',r'重大事项|摘要|概览'),('financial',r'财务|偿债|资产负债|经营成果|现金流')),
    'foreign':r'担保人|担保方|子公司|参股公司|全国|全省|全市|全行业',
    'basis':'Section hierarchy/purpose, complete financial qualifiers and nearby lexical evidence locate each citation; numeric equality is never a location signal',
    'counterexample':'Two equally supported citations remain ambiguous; a missing section does not prove a deleted fact.'}
DERIVED_RULES={
    'version':'financial-derived-rules-v1',
    'formulas':{'delta':'current-comparison','rate':'(current-comparison)/comparison*100',
                'share':'numerator/denominator*100','sum':'sum(disjoint_components)'},
    'direction':{'pattern':r'变动率|变动额|增长率|下降率|增幅|减幅|增加|减少|增长|下降|上升|变动|差额',
        'signed_tokens':('变动率','变动额','差额'),
        'families':(('增加','减少','变动'),('增长','下降','变动'),('上升','下降','变动'),
                    ('增幅','减幅','变动率'),('增长率','下降率','变动率'),('变动额','变动额','变动额'),('差额','差额','差额')),
        'basis':'A named direction and a nonnegative magnitude jointly express a signed change',
        'counterexample':'Do not infer a reason for a change or edit an unrelated predicate.'},
    'rate_link':{'pattern':r'^[\s，,]*(?:增幅|减幅|变动率|增长率|下降率)(?:为|是)?\s*$',
        'basis':'An immediately adjacent rate inherits the explicit preceding comparison',
        'counterexample':'An intervening account or comparison breaks anaphora.'},
    'sum':{'pattern':r'([^，,。；;：:\s=＝]+)[=＝]([^，,。；;]+)',
        'disjoint_sets':(('销售费用','管理费用','财务费用','研发费用'),),
        'basis':'The enterprise income-statement period expense categories are mutually exclusive; an explicit project formula selects the applicable categories',
        'counterexample':'A total and one of its members, duplicate terms, or an unspecified expense category do not prove an exhaustive combination.'},
}
FORMULA_RULES={
    'version':'financial-original-formulas-v1',
    'corroborated_totals':{'期间费用':(('销售费用','管理费用','财务费用'),('销售费用','管理费用','研发费用','财务费用'))},
    'basis':'Period-expense presentation can include research expense separately; only a unique component sum corroborated by an original historical amount establishes the applicable convention. Explicit formulas come from rejected-view original text.',
    'counterexample':'A changed historical amount, two matching conventions, missing inputs or an unstated formula cannot authorize a computed current value.'}
NARRATIVE_VERSION='financial-narrative-types-v1'
NARRATIVE_RULES={
    'constraint':{'pattern':r'不(?:得)?超过|不低于|不得低于|高于|低于|超过|达到.*条件',
        'basis':'A bound or condition is a normative predicate, not an observed amount',
        'counterexample':'A reported balance is not a threshold.'},
    'delta':{'pattern':r'增加|减少|增长|下降|上升|变动(?!率)|差额|增减',
        'basis':'A change amount needs two comparable observations and an explicit base',
        'counterexample':'An end balance is a single observation.'},
    'rate':{'pattern':r'增幅|减幅|变动率|增长率|下降率|同比|环比|增加|减少|增长|下降|上升',
        'basis':'A percentage change divides a change by its explicitly named comparison base',
        'counterexample':'A proportion divides simultaneous numerator and denominator.'},
    'rate_anaphora':{'pattern':r'^[\s，,]*(?:增幅|减幅|变动率|增长率|下降率)(?:为|是)?\s*$',
        'basis':'An immediately following named rate can reference the same preceding explicit change',
        'counterexample':'An intervening account, period or unrelated clause breaks the reference.'},
    'share':{'pattern':r'占|比重|比例',
        'basis':'A composition proportion binds a numerator and a denominator',
        'counterexample':'A change percentage has a comparison period.'},
    'subset':{'pattern':r'其中|不含|扣除|剔除|受限|关联方|前[零一二三四五六七八九十百\d]+大|长期部分|短期部分',
        'basis':'A restricted population needs explicit membership/perimeter evidence',
        'counterexample':'An unqualified whole-account balance has no restriction.'},
    'historical':{'pattern':r'历史|当年|原时点|历史快照',
        'basis':'An explicitly retained snapshot keeps its historical period',
        'counterexample':'An ordinary current-report comparison is not a retained snapshot.'},
    'year_end_base':{'pattern':r'较(?:上年末|上年年底|年初)|比(?:上年末|年初)',
        'basis':'Year-beginning and prior year-end refer to the preceding closing balance',
        'counterexample':'Year-on-year interim flows use the same interval one year earlier.'},
    'year_on_year_base':{'pattern':r'同比|较上年同期|比上年同期',
        'basis':'Year-on-year compares matching intervals in adjacent years',
        'counterexample':'Prior year-end is not the previous interim flow.'},
    'explicit_base':{'pattern':r'(?:较|相比于|比)\s*',
        'basis':'An explicitly dated comparison can identify its base without column order',
        'counterexample':'The nearest source column is not an implicit comparison basis.'},
}
PERIOD_VERSION = 'financial-period-binding-v1'
PERIOD_RULES = {
    'source_report_context': {
        'label':r'^(?:报告期间|报表期间|财务报告期|截至|截止)?[:：()（）\s]*$',
        'financial_title':r'财务报表|财务报告|资产负债表|利润表|现金流量表',
        'title_tail':r'^(?:[\s:：()（）]|合并|母公司|年度|半年度|季度|中期|财务报表|财务报告|资产负债表|利润表|现金流量表|附注|及其|及|报告)*$',
        'relative':r'^(?P<when>本期|本年|上期|上年|期末|期初|年初)(?:金额|余额|数|发生额|账面价值)?$',
        'basis':'A unique report coverage declaration in original front matter/headers binds relative source columns. Opening means the day before an explicit reporting start; prior year preserves the same interval. Explicit column dates retain their own authority.',
        'counterexample':'Events, entity-name dates, multiple conflicting report periods and a requested target cutoff cannot supply missing source coverage.'},
    'report_period_inventory': {
        'purpose':'financial','roles':('coverage','data','interval','comparison','unbound'),
        'basis':'A literal period in a financial chapter is a frozen requirement even without a recognized amount label; an already bound fact or table carries its own period, while an unbound declaration needs explicit review.',
        'counterexample':'Corporate events, dates inside a legal entity name and unrelated chapter dates are not current financial-report cutoffs; absence of a bound amount does not authorize rolling a date.'},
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
    'original_retention': {
        'statement_caption':r'资产负债表|利润表|现金流量表',
        'non_financial_row':r'(?:项目|科目|类别|指标|序号|行次|附注|页码|页次|编制单位|金额单位|单位名称)',
        'basis':'After whole-original rejection integrity is proved, an unsupported numeric model edit may preserve the same uniquely bound original fact: table purpose, row path, literal label, full column period/measurement claim and unit. Rolled bands may move this fact to another physical column, so write its immutable original literal while preserving that physical column rejection history. A captionless table is eligible only inside an explicit financial chapter and with a unique complete observed row structure in original/model/trial; identical anonymous tables remain ambiguous. The fact remains pending, never source-certified.',
        'counterexample':'Keep source-verified model updates. A changed period, label, owner, unit, ambiguous duplicate table, metadata row, other author, missing immutable original or non-reversible original cannot authorize restoration by location.'},
    'report_entity_title': {'pattern':r'^([^:：；;]*(?:有限责任公司|股份有限公司|有限公司|股份公司))(?=(?:\d{4}年[^:：；;]*?)?(?:合并|母公司)?(?:资产负债表|利润表|现金流量表|财务报表|财务报告|审计报告))',
        'basis':'A legal entity prefix on a report title identifies that table/report owner',
        'counterexample':'A counterparty mention in a sentence or a scope-only 母公司 caption does not identify a legal owner.'},
    'derived_clause': {'pattern':r'增加|减少|增长|下降|变动|差额',
        'basis':'Changes and differences are derived amounts with a comparison basis',
        'counterexample':'A changed amount is not a reported end balance.'},
    'reference_prefix': {'pattern':r'(?:发行人|本公司|合并|母公司|披露的|披露|所列|报告的)*',
        'basis':'Explicit owner and scope prefixes qualify an ordinary account citation',
        'counterexample':'An unknown business/category prefix is retained rather than stripped.'},
    'reference_amount_suffix':{'pattern':r'(?:金额|数值)$',
        'basis':'A grammatical amount/value suffix does not change the named account measurement',
        'counterexample':'余额、原值、净额 and other measurement claims cannot be stripped.'},
    'statement_equations': {
        'equations':(('资产总计',('负债合计','所有者权益合计')),
                     ('净利润',('归属于母公司所有者的净利润','少数股东损益')),
                     ('净利润',('持续经营净利润','终止经营净利润'))),
        'basis':'Financial statement presentation: accounting equation and mutually exclusive profit attribution/operation components',
        'counterexample':'Do not mix entity, scope, interval, measurement or restricted perimeters; missing components are unknown.'},
}
VOCABULARY = {
    'publisher_declaration': {'pattern':r'(?:编制单位|单位名称)[:：]\s*([^:：；;\r\n]+?)(?=\s+(?:[\u4e00-\u9fff]+\d+表\s+)?(?:金额单位|单位)[:：]\s*(?:人民币)?(?:亿元|万元|元)(?:\s|$)|[:：；;\r\n]|$)', 'basis':'Publisher fields preserve legal word boundaries; an adjacent explicit monetary-unit field, optionally preceded by a generic financial form code, is a separate metadata field rather than part of the publisher. Both extractors apply this lexical rule independently.', 'counterexample':'Unknown suffixes and legal names containing unit vocabulary remain literal; a foreign or conflicting publisher cannot be replaced by a requested issuer prefix.'},
    'report_title': {'pattern':r'财务报表附注|财务报表|会计报表|财务报告|审计报告|半年度|年度|季度|\d{4}年', 'basis':'An issuer-prefixed report title identifies the reporting entity', 'counterexample':'A sentence mentioning the issuer and another entity does not.'},
    'supplement_caption': {'pattern':r'补充资料|补充信息|补充说明|净利润调节', 'basis':'Supplementary reconciliation has its own report role', 'counterexample':'A primary statement total is not an adjustment component.'},
    'caption_owner': {'pattern':r'发行人|本公司|合并|母公司', 'basis':'Owner references and consolidation scope are separate identity dimensions', 'counterexample':'Keep an unrecognized population qualifier.'},
    'caption_structure': {'pattern':r'明细|情况|构成|分类|按|的|表', 'basis':'Equivalent presentation words do not change the note population', 'counterexample':'账龄、性质、受限 and an unknown qualifier remain in the parent perimeter.'},
    'caption_unit': {'pattern':r'(?:金额单位|单位)[:：]?(?:人民币)?(?:亿元|万元|元)', 'basis':'Display unit is recorded separately', 'counterexample':'Do not remove the note population.'},
    'caption_number': {'pattern':r'^(?:表[零一二三四五六七八九十百\d]+(?:[-—][零一二三四五六七八九十百\d]+)*[:：.]?|(?:[一二三四五六七八九十百\d]+[、.]|\([一二三四五六七八九十百\d]+\))+)', 'basis':'Document-local enumeration is not a financial identity', 'counterexample':'Member names are not enumeration.'},
    'member_number': {'pattern':r'^(?:[一二三四五六七八九十百\d]+[、.]|\([一二三四五六七八九十百\d]+\))+', 'basis':'An ordinal prefix presents a named member; it does not rename the legal entity', 'counterexample':'A name containing an ordinal without a delimiter remains intact.'},
    'header_context': {'pattern':r'(?:本期|本年|上期|上年|期末|期初|年初)(?:金额|余额|数|发生额|账面价值)|资产负债表|现金流量表|利润表|本期|本年|上期|上年|期初|期末|年初|金额|人民币|单位|万元|亿元|元|占比|比例|比重|公司|其中|%|倍', 'basis':'Existing parser period/scope/measure labels are not column members', 'counterexample':'An unrecognized region, counterparty or component remains unknown.'},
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
    'statement_item_namespace': {
        'families':('balance','income','cash'),
        'non_items':('合计','总计','小计','项目','科目','类别','金额','指标',''),
        'metadata':r'^(?:报表|表格)?(?:行次|序号|附注|页码|页次|编制单位|金额单位|单位名称)+(?:[:：].*)?$',
        'blocked_title':r'附注|明细|构成|结构|账龄|补充|调节|事项|摘要',
        'unconfirmed_label':r'(?:未|尚未)(?:明确|识别|确定)(?:计量|口径|分类|科目|项目)|待(?:核实|确认|核对)(?:计量|口径|科目|项目)|(?:未知|未解析)(?:计量|口径|科目|项目)',
        'basis':'A directly labelled item in an explicit primary statement is identified by its canonical row literal and report role. An internal role/name lookup namespace is representation, not a financial concept or a child member. Measurement follows the statement role and explicit column terms, never an account allowlist.',
        'counterexample':'A namespace from another role, an unproven parent path, a note/member/whereof row, an entity identifier or form metadata cannot become a whole statement account. An explicit measurement/meaning disclaimer remains pending; an accounting recognition term alone is not such a disclaimer.'},

    'analysis_named_account': {
        'blocked_caption':r'账龄|受限|受到限制|前[零一二三四五六七八九十百\d]+大|按.*(?:性质|对象)|账面余额|账面原值|账面净值|原价|减值|折旧|有息|期限',
        'basis':'A row explicitly naming an unqualified standard account in the target financial-analysis chapter cites the whole statement account; member rows and qualified note captions retain their identities.',
        'counterexample':'A note total, ageing amount, gross/valuation column or restricted population does not establish a whole-account carrying amount.'},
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

