import { isDeepStrictEqual } from 'node:util';
import { nafmiiUpdateLabel, resolveNafmiiUpdate, type UnifiedAuthoringInput, type UpdateDetails } from '@bondbuddy/contracts';

type Manifest = { market: string | null; update_details: UpdateDetails; authoring: UnifiedAuthoringInput };
/** Only new immutable inputs with an explicit policy pin change generation scope. */
export function nafmiiUpdateInstructions(manifest: Manifest): string {
  const pin = manifest.authoring.nafmii_update;
  if (!pin || manifest.authoring.review_revision || manifest.authoring.review_result) return '';
  const expected = resolveNafmiiUpdate(manifest.market, manifest.update_details).plan;
  if (!expected || !isDeepStrictEqual(expected, pin)) throw new Error('INPUT_REVISION_CONFLICT');
  const scope = pin.mode === 'chapter_eight'
    ? '简易更新：原章节的财务数据、报告期间和分析文字保留，不替换、不顺延。仅在第七章后新增第八章披露最新一期；原第八章及以后顺延，目录及交叉引用同步修改。第八章保留原三年或三年一期，并追加最新一期，严禁删除或替换历史一期。例外：重大事项在重要提示及第八章同步披露。经营/财务/资信/重大事项内容及计算、比较口径逐项按锁定知识落实。'
    : '全文更新：按锁定更新知识中的全文更新范围逐章替换、重算和更新分析；重要提示、风险、经营业务、财务、资信及MQ情形同步处理，统一新报告期口径，保留无关条款和原有版式。';
  const tableInstructions=pin.version==='nafmii-update-v2'?'\n按用户手填的target.details.nafmii_update.plan和agencies落实创新品种、担保、分期发行及牵头/联席主承销商、簿记管理人、存续期管理人、律师事务所等角色；发行金额和用途采用target.details对应字段，不能漏用或把未确定写成否。担保人本报告期审计报告须实际阅读，不能只凭材料角色或用户勾选认定内容齐全；会计师事务所从最新审计报告读取。外部核实结果见external_verification，只有实际查询记录与返回原文一致的来源才可作核实候选；仍核对同一主体、事实时点与官方全文。未执行、查无结果、来源不匹配或受访问限制的，列入交付说明待补，不写无变化、无诉讼或无执行记录。公开查询不能冒充登录法院系统或人工履职。':'';
  return `\n本次交易商协会更新范围（${pin.version}，用户手动确认）：${nafmiiUpdateLabel(pin)}。${pin.reason}\n${scope}\n此范围约束通用全文同步更新指令和默认补充说明；简易更新不得因默认说明要求“同步全文”而扩展修改范围。必须完整阅读锁定的 knowledge/nafmii/update-20261217.md，落实具体更新位置、数据口径和校验要求。知识是用户提供的编制方法，不代表监管核验通过；具体工具的专项要求继续适用，PPN不自动套公募M表，DFI不默认等于MTN。缺少原始材料时保留原稿原值原时点，缺口写入交付说明，不得写成无重大变化。继续按宿主既有修订版Word交付规则输出，不增加正文更新说明或伪造核查记录。${tableInstructions}`;
}
