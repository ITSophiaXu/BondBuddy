# 募集说明书更新范围与原文保留（#1897）

本规则依据Issue #1897正文、评论7517727126及用户随后确认的1–8条执行。用户已确认按条件修订后开始实现；实现、自测完成后先回报，等待用户确认后再合并到development/v1.0.3。不授权生产发布。

## 范围
1. 审计报告、财务报表（附注、科目明细）中的报告期财务数据，全文同口径出现位置更新。
2. 只修改必要联动的数字、期间、方向与趋势，补写有材料依据的新报告期分析；仍适用历史分析逐字保留。
3. 对应非财务材料只允许更新对应章节的差异事实；无材料保留原文并列待确认。明确用户要求按其范围处理。
4. 已填target.details信息视为用户明确提供，仅改对应差异；未填字段不放开修改，0不是空值。不得新增未填写的批准、签署等状态。
5. 知识、规则及参考募集书不是对应材料；新披露要求不能扩大范围。审计/附注非财务事项不能提供非财务风险修改资格。
6. 原文发行条款、机构、批准、增信既无对应材料、表单也未填时保留原文、原值和原时点，在待人工确认固定列一条。

## 表单字段
来源：packages/contracts/src/update-project.ts的UpdateDetailsSchema，经实际file-authoring-stage.ts写入input.json的target.details。

| 字段 | 允许主题 |
| --- | --- |
| registration_amount | registration |
| issuance_amount | issue_terms |
| bond_terms | issue_terms |
| underwriting | agencies |
| other_agencies | agencies |
| rating_enhancement | rating, guarantee |
| funding_uses | fund_use |
| other_information | 按具体内容形成有限主题，无默认放行 |
| supplementary_notes | 按具体内容形成有限主题，无默认放行 |

target_reporting_periods/reporting_cutoff只控制财务期间，不改历史事件日期；source_prospectuses、format_template、authoring_mode等属于定位/配置，不提供事实修改权限。
宽自由文本必须对应具体主题、真实用户引文和实际范围，不能报“用户已要求”就取得全部权限。

## 固定主题与原稿常见章节
财务主题不限章节但须绑定财务事实。非财务主题由原稿实际标题定位，按最具体常见标题归类；不能相信模型自报的章节。无法可靠定位或落在允许章节外，拦截或待确认。

| 主题代码 | 内容 | 章节代码 |
| --- | --- | --- |
| financial_data | 财务数据 | * |
| financial_link | 必要财务联动 | * |
| financial_analysis | 新报告期分析 | * |
| registration | 注册额度及注册事实 | issue, summary |
| issue_terms | 发行金额及债券条款 | issue, summary, risk |
| agencies | 承销及发行机构 | agencies, issue, summary |
| rating | 评级事实 | credit, issue, guarantee, summary, risk |
| guarantee | 担保及增信合同事实 | guarantee, issue, credit, summary, risk |
| fund_use | 募集资金用途 | fund_use, project, issue, summary, risk |
| project | 对应项目事实 | project, fund_use, business, summary, risk |
| prior_fund_use | 前次募集资金使用 | fund_use, investor_protection |
| trustee | 对应受托管理及履约事实 | investor_protection, debt, fund_use |
| issuer_profile | 公司登记及基本事实 | issuer, summary |
| ownership | 股权及控制关系事实 | issuer, governance |
| governance | 治理制度及决议事实 | governance, issuer, investor_protection |
| personnel | 人员任职及履历事实 | personnel, governance, issuer |
| credit_records | 信贷及信用记录 | credit, debt, legal, risk |
| legal_records | 诉讼失信处罚事实 | legal, credit, risk, summary |
| legal_project | 具体法律文件对应项目事实 | legal, issue, issuer, guarantee, fund_use, investor_protection |
| debt | 对应债务事实 | debt, credit, finance, risk, summary |
| facilities | 对应银行授信事实 | credit, debt, finance, risk |
| outstanding_bonds | 存续债券事实 | debt, credit, investor_protection |
| guarantor_profile | 担保人资质及基本事实 | guarantee, credit, summary |
| collateral | 抵质押资产事实 | guarantee, finance, risk |
| business | 对应业务经营事实 | business, issuer, risk, summary |
| industry | 对应行业事实 | industry, business, issuer, risk |

| 章节代码 | 常见原稿标题 |
| --- | --- |
| summary | 重大事项提示、募集说明书摘要、重要提示 |
| risk | 风险因素、风险提示 |
| issue | 发行概况、发行条款、本次发行基本情况、本期发行安排 |
| issuer | 发行人基本情况、发行人概况、公司基本情况 |
| business | 业务经营、业务情况、经营情况、主营业务 |
| industry | 行业情况、行业环境、行业地位、行业分析 |
| governance | 公司治理、治理结构、组织架构、内部控制 |
| personnel | 董事、监事、高级管理人员、董监高、重要人员 |
| finance | 财务会计信息、财务状况、财务分析、财务报表、会计政策 |
| credit | 资信状况、信用状况、信用评级、评级情况 |
| debt | 有息债务、债务融资、债务情况、存续债券 |
| guarantee | 增信机制、担保情况、偿债保障、抵质押 |
| fund_use | 募集资金用途、募集资金使用、前次募集资金 |
| project | 投资项目、募投项目、项目建设 |
| legal | 诉讼、仲裁、行政处罚、合法合规 |
| agencies | 发行有关机构、本次发行有关机构、中介机构、承销 |
| investor_protection | 受托管理、投资者保护、债券持有人 |

## 上传材料分类映射
上传role来自M1_UPLOAD_MATERIAL_ROLES，按manifest和材料版本核对并传入materials[i].role。固定分类只作粗筛，白名单内仍绑定材料ID、原件定位、目标主体和事实差异。相同事实不改；事实片段外措辞不改。

| role | 允许主题代码 | 限制 |
| --- | --- | --- |
| historical | 无默认可改主题 | 只读原稿或参考信息；不允许据此改措辞、结构、版式或任何事实，无可改主题。 |
| reference | 无默认可改主题 | 只读原稿或参考信息；不允许据此改措辞、结构、版式或任何事实，无可改主题。 |
| audit | financial_data, financial_link, financial_analysis | 财务数据全文对应位置更新；其中非财务信息不能放开其他章节。 |
| financial | financial_data, financial_link, financial_analysis | 核对期间、合并/母公司、范围及单位；不放开非财务事实。 |
| interimFinancial | financial_data, financial_link, financial_analysis | 累计与单季、审计范围和比较期间分别识别，不机械覆盖历史年度。 |
| notes | financial_data, financial_link, financial_analysis | 附注中的非财务事项不是第3条对应材料；担保金额与合同条款分开。 |
| accountDetails | financial_data, financial_link, financial_analysis | 保留主体、科目、期间、范围及口径；不推定已审计或补造增长原因。 |
| issuancePlan | registration, issue_terms, agencies, fund_use | 仅本方案明确的发行对象、规模、期限等差异；不证明批准已生效或其他未载事实。 |
| fundUse | fund_use, project | 只改方案明确的用途、金额、项目及安排，不扩展到未涉及的债券条款。 |
| feasibility | project | 测算不写成已实现；不能据可研推定取得审批、土地或担保资格。 |
| priorFundUse | prior_fund_use | 绑定具体债券、期间、使用及余额，不移用于本期用途。 |
| trusteeReport | trustee, outstanding_bonds, prior_fund_use | 仅报告实际记载且属目标对象的差异，不放开全篇业务和新期承诺。 |
| resolutions | registration, issue_terms, fund_use, governance, personnel | 按决议具体议题与效力更新，不把授权、拟议事项写成已实施事实。 |
| corporate | issuer_profile, ownership | 先按实际文件细分；营业执照不放开业务、行业、诉讼等其他内容。 |
| registry | issuer_profile, ownership, personnel | 按查询时点与公示字段更新；登记不能单独证明实缴、履职或全部控制关系。 |
| credit | credit_records, debt, facilities | 绑定对象和报告时点，不从未列示推定不存在全部逾期或其他法律风险。 |
| creditCompliance | legal_records, credit_records | 只改具体记录及已有查询范围，不扩大为全域无风险结论。 |
| issuerStatement | issuer_profile, ownership, governance, personnel, credit_records, legal_records, debt, facilities, business, project, guarantee, fund_use | 按说明题目及实际内容细分，保留发行人自述属性，不变成已独立核查结论。 |
| rating | rating | 区分主体与债项、担保人与发行人，不将评级报告当作全篇事实授权。 |
| legal | legal_project | 先区分本项目意见、合同等具体文件；通用法条和知识资料不能单独证明发行人事实或放开全章。 |
| debt | debt | 只改材料明确的债项、余额、期限、利率及范围，不能混用全部与有息债务。 |
| bankFacilities | facilities | 绑定银行、主体、时点与条件；未使用额度不当然等于无条件可提款。 |
| facilityEvidence | facilities | 只改文件明确的授信安排，不替代担保合同或承诺融资必然可得。 |
| outstandingBonds | outstanding_bonds | 区分具体批次和时点，不能移作本期新债发行条款。 |
| guarantee | guarantee | 只改合同明确且与原稿不一致的主体、对象、方式、期限、责任范围等，不连带改行业和其他合同。 |
| guarantorMaterials | financial_data, financial_link, financial_analysis, rating, guarantor_profile | 先区分实际文件类型和担保人身份；担保人审计材料不能放开其非财务章节，亦不能证明本期担保合同条款。 |
| collateralMaterials | collateral | 以实际权属、评估、登记等文件为限；估值不证明抵押已设立或合同已生效。 |
| business | business | 只改材料覆盖的业务、产品、区域、经营指标等差异，不放开无关行业或治理表述。 |
| governance | governance | 制度规定不等于已实际履职，不据此编造会议、内控执行或访谈记录。 |
| personnel | personnel | 按主体、人员、任免及生效日核对，不推定资格核查或履职已完成。 |
| industry | industry | 只更新原稿中对应主题、期间和范围的事实差异，不整章重写，不据行业数据推定发行人业绩或地位。 |
| other | 无默认可改主题 | 无默认可改主题；按实际内容细分并绑定证据后才能处理，无法确定时原文保留、待人工确认。 |

五类财务角色共用financial_data、financial_link、financial_analysis；新期原因需材料依据。historical/reference只读，无可改主题；other无默认放行。宽分类按实际内容细分和逐事实证据处理，不能解锁整章。
新更新以PR #1824限定的同企业、同品种及必需审计/财务材料为前提；母/子公司旧任务恢复语句保持在旧文本，不改变旧任务范围。

## 协议与宿主检查
新任务使用direct-docx-rules-v3、direct-task-scope-v1和direct-batch-v2。每项含location、old、new、topic、reason、sources，非财务事实修改还须facts=[{before,after}]。
来源只接受实际material定位引文、已填target.details字段或真实用户明确要求。知识与基线没有新事实权限。
apply保留其他独立正确改动，被拦项保留原文、列待确认；最终稿再独立对照真实文字差异、来源、章节和未改文字格式。结构脚本必须使用同一ledger，漏登记不能绕过最终检查。范围检查是确定的粗筛和引文绑定，不等于法律事实或因果质量已获人工核验。
财务自动补改的纯数字变化只在冻结财务计划实际核对为correct时认作宿主财务修改；不放开其他文字修改。

## 版本与实际文本留痕
旧direct-task.md及direct-docx-rules-legacy.ts保留v1.0.3对应源文件字节；v1/v2渲染使用旧规则，不因新版替换它们。
v1.0.2、v1.0.3原都标v2而文本不同，旧运行应依其锁定快照，不能只按v2猜原文本。新版本显式改v3，新增提示词文件逐句替换冲突原文，而不是只加前言。
delivery.json由宿主记录prompt_template_sha256、实际选用prompt_sha256、rule_list_text_sha256、assembled_task_sha256、实际model_prompt_sha256及范围策略/冻结记录SHA-256。模型不得自行生成这些留痕。输入中旧任务不新增字段以保持恢复比较。

旧文件指纹（固定提交d4341e6f）：
- direct-task.md：7090 B，aaab0dfd9660abde1c3a360b2ed9390592c74269172a59299ef3ed15f55ba402。
- direct-docx-rules.ts归档：3548 B，1b5b607f6fa348813ee7c0afb4ab0282147e98ba980f638ab43f88a1c3acac2e。

## 两组A1及未覆盖
scope_miss_report.py只生成伴随报告，不修改既有冻结清单或评分器。原A1与按三条范围候选校正A1分别报数，并逐ID列候选排除理由；财务漏改、存疑主题、存在对应材料/已填字段/明确要求的条目不能因为没改出来而被排除。
正式豁免由Lei在#1882决定；#1892财务数字/期间口径保持不变。#1868 A4门槛不能抵消本单范围外修改。
当前没有可确认的v18分支/提示词位置，等待Lei指明，不声称v18路径已改。现有冻结v18实际A1尚未运行，不拿合成测试计数冒充实测。
控制编辑/无原稿等其他旧路径不因本单新增权限；实施回报逐路径说明，不把当前direct验证当作全产品验收。

## 验证与交付
覆盖：所有上传角色、表单空值/0/单位、旧分析、相同事实换写、合同与行业越界、错主体/假引文、禁止性要求、局部失败、最终脚本绕过、未改文字格式、原生no-op、旧协议和版本字节。
真实模型与LibreOffice分页、固定v18金样及本地用户验收分别记录，未执行不称通过。
代码与自测完成后提交PR，先在#1897评论回报，未经用户确认不合并、不关闭Issue、不部署。

## 实施补充边界
other保持无默认可改主题。仅在原件内容可独立识别所报content_role时，继续按该已有类型核对；当前便利apply支持DOCX/TXT/MD子类型确认，其他格式不猜测，列待确认。宽分类尚未明确时，双A1伴随报告不得据此宣称本案没有对应材料。
模型范围检查与宿主财务补改分两次进行；重复数字表先按物理位置对应，宿主补改只允许独立核对为correct的精确数字/期间区间及有源新增科目标签。合法新增行中的空格不计作文字变化。
存在明确材料更正旧原因时，可用correction和逐事实before/after作最小更正；仅填一个reason标签不足以解锁历史分析。

发布依赖：本次无数据库迁移和新增依赖。API开始创建v3输入前，需要本批worker具备v3能力；旧worker不能处理v3输入。统一发布者须协调组件并保留v3在途任务的恢复兼容，不可直接回滚到只认识v1/v2的worker。本PR不执行发布。
