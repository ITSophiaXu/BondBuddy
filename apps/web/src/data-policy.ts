import type { DataPolicy } from '@bondbuddy/contracts';
import type { ApiClient } from './api';
import { dataPolicyCopy } from './data-policy-copy';
import { esc } from './ui';

// Legal documents and deletion actions; retention windows always come from the API policy.
let cached: Promise<DataPolicy> | undefined;
function policy(api: ApiClient) {
  cached ??= api.dataPolicy().catch(error => { cached = undefined; throw error; });
  return cached;
}
const unavailable = '暂时无法读取当前保存与清理期限，请稍后刷新。项目资料需上传至平台保存和处理；使用 AI 功能时，任务所需内容会交由模型服务商处理。';

export function renderUploadPolicyNote(_api: ApiClient, target: HTMLElement | null) {
  if (target) target.innerHTML = '<a href="#/account?section=data">数据保存与删除说明</a>';
}

export async function renderDataPolicyPage(api: ApiClient, shell: (content: string, section: string) => void, current: () => boolean, kind: 'terms' | 'privacy' = 'privacy') {
  const terms = kind === 'terms';
  const heading = terms ? '用户协议' : '隐私政策';
  const frame = (body: string) => `<article class="legal-document"><a class="back-link" href="#/">← 返回我的项目</a><nav class="legal-tabs" aria-label="协议与隐私"><a href="#/terms" ${terms ? 'aria-current="page"' : ''}>用户协议</a><a href="#/data-policy" ${!terms ? 'aria-current="page"' : ''}>隐私政策</a></nav><header class="legal-heading"><p class="eyebrow">BondBuddy</p><h1>${heading}</h1><p class="muted">${terms ? '了解服务如何使用，以及你与平台各自的责任。' : '了解资料的使用范围、访问边界，以及保存和删除方式。'}</p></header>${body}</article>`;
  const section = (title: string, text: string) => `<section class="data-policy-section"><h2>${esc(title)}</h2><p>${esc(text)}</p></section>`;
  shell(frame('<p role="status">正在读取说明…</p>'), 'policy');
  const [policyResult, agreementResult] = await Promise.allSettled([terms ? Promise.resolve(null) : policy(api), api.agreement()]);
  if (!current()) return;
  const contact = agreementResult.status === 'fulfilled' ? agreementResult.value.support_contact : null;
  const support = section('联系与协助', contact ? `对服务使用或资料处理有疑问，或需要协助行使查阅、更正、删除等权利，请联系：${contact}。` : '你可在工作区管理项目资料，在“我的账号”的设置中修改密码、管理登录会话或申请注销。如需进一步协助，请通过平台提供的支持渠道联系。');
  if (terms) {
    shell(frame(
      section('服务与使用范围', 'BondBuddy 为债券项目提供资料整理、文稿编制、复核和问答等辅助功能。具体可用能力以工作区实际开放的功能为准。注册前请阅读本协议及隐私政策，自主决定是否使用服务。') +
      section('账号与资料授权', '请妥善保管账号和密码，并仅上传你有权使用、且符合所在机构保密要求的资料。涉及个人信息、商业秘密或其他敏感内容时，请先确认处理权限，并按需要脱敏。你保留上传资料的原有权利；使用服务即授权平台为保存项目、执行你发起的任务和向你提供结果进行必要处理，具体方式见隐私政策。') +
      section('任务与成果使用', '请在发起任务前核对材料、目标期间和处理要求。AI 输出可能存在遗漏或错误，文稿、分析和核查线索应由项目组结合原始资料及适用规则复核。平台输出不代表已完成专业签发、盖章或监管审核。请勿利用服务实施违法活动、侵害他人权益或绕过访问权限。') +
      section('积分与费用', '涉及付费功能时，请先查阅“我的账号”中展示的价格、积分及退款规则，并留意任务页面的费用提示。适用范围、任务执行与结算状态以相应页面及记录为准；本协议不另行设定价格或扩大扣费授权。') +
      section('资料管理与服务调整', '你可以按隐私政策说明删除材料、删除项目或申请注销账号。重要成果请及时下载留存。服务能力、协议或隐私处理规则发生实质调整时，平台应以适当方式告知适用范围；需要重新同意的，应在你确认后再适用。') + support
    ), 'policy');
    return;
  }
  const introduction = `<div class="privacy-summary"><strong>你的项目资料，由你管理</strong><p>资料按账号隔离，上传不等于公开。你可按下方说明管理和删除资料。</p></div>`;
  const account = section('账号与使用信息', '为创建账号、验证登录和保障账号安全，平台处理用户名、登录凭据及必要的会话与安全记录；任务用量和积分记录用于任务恢复、费用核对及问题排查。');
  if (policyResult.status !== 'fulfilled' || !policyResult.value) {
    shell(frame(introduction + account + `<p class="legal-unavailable" role="status">${esc(unavailable)}</p>` + support), 'policy');
    return;
  }
  const copy = dataPolicyCopy(policyResult.value);
  shell(frame(introduction + account + section('项目资料与 AI 处理', copy.processing) + section('保存期限', copy.retention) + section('删除与注销', copy.deletion) + section('备份与清理', copy.backup) + support), 'policy');
}

/** Delegated handlers for `data-delete-material` buttons and the `#delete-project` button on the project page. */
export function bindDeletionActions(api: ApiClient, projectId: string, done: { canEdit?: () => boolean; material: (materialId: string) => void; project: () => void; error: (error: unknown) => void }) {
  const deleting = new Set<string>();
  document.querySelector('#materials-title')?.closest('section')?.addEventListener('click', event => {
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>('[data-delete-material]');
    if (!button || button.matches(':disabled') || done.canEdit?.() === false || deleting.has(button.dataset.deleteMaterial!) || !window.confirm('删除后这份材料立即无法访问，原件和衍生内容会按数据说明中的时限清理，无法恢复。确定删除吗？')) return;
    const materialId = button.dataset.deleteMaterial!;
    deleting.add(materialId); button.disabled = true;
    api.deleteMaterial(projectId, materialId).then(() => done.material(materialId), error => { button.disabled = false; done.error(error); }).finally(() => deleting.delete(materialId));
  });
  const projectButton = document.querySelector<HTMLButtonElement>('#delete-project');
  projectButton?.addEventListener('click', () => {
    if (!window.confirm('删除项目会同时删除其全部材料和成果，立即无法访问，并按数据说明中的时限从平台存储中清理，无法恢复。确定删除吗？')) return;
    projectButton.disabled = true;
    api.deleteProject(projectId).then(done.project, error => {
      projectButton.disabled = false;
      done.error(error);
    });
  });
}
