import {MARKET_LABELS,OFFERING_LABELS,isMarketOffering,type Market,type Offering} from '@bondbuddy/contracts';
import {directDocxRuleList as legacyRuleList} from './direct-docx-rules-legacy.js';
export const DIRECT_DOCX_RULE_LIST_VERSION='direct-docx-rules-v3';
export const DIRECT_DOCX_PREVIOUS_RULE_LIST_VERSION='direct-docx-rules-v2';
export const DIRECT_DOCX_LEGACY_RULE_LIST_VERSION='direct-docx-rules-v1';
export const DIRECT_DOCX_PROMPT_VERSION='direct-task-scope-v1';
export const DIRECT_DOCX_RULE_VERSIONS=[DIRECT_DOCX_RULE_LIST_VERSION,DIRECT_DOCX_PREVIOUS_RULE_LIST_VERSION,DIRECT_DOCX_LEGACY_RULE_LIST_VERSION] as const;
export function directDocxRuleList(market:Market|null,offering:Offering|null,version:string=DIRECT_DOCX_RULE_LIST_VERSION):string|null {
  if(!market||!offering||!isMarketOffering(market,offering))return null;
  if(version!==DIRECT_DOCX_RULE_LIST_VERSION)return legacyRuleList(market,offering,version);
  return '规则清单 '+version+'｜'+MARKET_LABELS[market]+'｜'+OFFERING_LABELS[offering]+'\n'+
    '按本次锁定的三条范围更新，尽可能保留原文，必要时才改动。财务数据在全文同口径位置同步更新；只作必要联动并补写有材料依据的新报告期分析，仍适用历史分析逐字保留。\n'+
    '本市场、品种涉及的发行条款、注册、机构、募集资金用途、重大事项、偿债安排和风险等非财务事实，只在用户上传对应非财务材料或填写对应本期表单信息、提出明确要求时核对更新，且只改与原稿不一致的事实。没有对应材料或已填信息时保留原文、原值和原时点，列待人工确认，不清空已有内容。\n'+
    '财务报告及附注中的非财务事项不能放开其他章节；风险章节里的财务数据正常更新，新增非财务风险须有对应非财务材料或明确要求。\n'+
    '知识文件、规则清单和相似企业参考募集书不是对应材料；新披露要求不能扩大修改范围，相关缺口列入 output/delivery.md 的待人工确认。\n'+
    '空表单字段不放开修改；已填字段只修改对应差异，不自动推定批准、签署、评级原件核验等未填写事实。不要因同段有数字而重写整段，不为润色、统一文风或同义改写制造修改。不新增逐处核查批注，不把内部待核话语批量写入正文。';
}