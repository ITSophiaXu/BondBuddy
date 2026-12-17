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
  return `\n本次交易商协会更新范围（${pin.version}，用户手动确认）：${nafmiiUpdateLabel(pin)}。${pin.reason}\n${scope}\n此范围约束通用全文同步更新指令和默认补充说明；简易更新不得因默认说明要求“同步全文”而扩展修改范围。必须完整阅读锁定的 knowledge/nafmii/update-20261217.md，落实具体更新位置、数据口径和校验要求。知识是用户提供的编制方法，不代表监管核验通过；具体工具的专项要求继续适用，PPN不自动套公募M表，DFI不默认等于MTN。缺少原始材料时保留原稿原值原时点，缺口写入交付说明，不得写成无重大变化。继续按宿主既有修订版Word交付规则输出，不增加正文更新说明或伪造核查记录。`;
}
