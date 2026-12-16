import type { DataPolicy } from '@bondbuddy/contracts';
import type { ApiClient } from './api';
import { dataPolicyCopy } from './data-policy-copy';
import { privacySections, termsSections, TERMS_INTRODUCTION, PRIVACY_INTRODUCTION, type LegalSection } from './legal-documents';
import { esc } from './ui';

// Legal documents and deletion actions; retention windows always come from the API policy.
let cached: Promise<DataPolicy> | undefined;
function policy(api: ApiClient) {
  cached ??= api.dataPolicy().catch(error => { cached = undefined; throw error; });
  return cached;
}
export function renderUploadPolicyNote(_api: ApiClient, target: HTMLElement | null) {
  if (target) target.innerHTML = '<a data-telemetry-id="data-policy.a-001" href="#/account?section=data">数据保存与删除说明</a>';
}

export async function renderDataPolicyPage(api: ApiClient, shell: (content: string, section: string) => void, current: () => boolean, kind: 'terms' | 'privacy' = 'privacy') {
  const terms = kind === 'terms';
  const heading = terms ? '用户协议' : '隐私政策';
  const frame = (body: string) => `<article class="legal-document"><a data-telemetry-id="data-policy.a-002" class="back-link" href="#/">← 返回我的项目</a><nav class="legal-tabs" aria-label="协议与隐私"><a data-telemetry-id="data-policy.a-003" href="#/terms" ${terms ? 'aria-current="page"' : ''}>用户协议</a><a data-telemetry-id="data-policy.a-004" href="#/data-policy" ${!terms ? 'aria-current="page"' : ''}>隐私政策</a></nav><header class="legal-heading"><p class="eyebrow">BondBuddy</p><h1>${heading}</h1><p class="muted">${terms ? '了解服务如何使用，以及你与平台各自的责任。' : '了解资料的使用范围、访问边界，以及保存和删除方式。'}</p></header>${body}</article>`;
  const section = (item: LegalSection) => `<section class="data-policy-section"><h2>${esc(item.title)}</h2>${item.paragraphs.map(text => `<p${item.status ? ' class="legal-unavailable" role="status"' : ''}>${esc(text)}</p>`).join('')}</section>`;
  shell(frame('<p role="status">正在读取说明…</p>'), 'policy');
  const [policyResult, agreementResult] = await Promise.allSettled([terms ? Promise.resolve(null) : policy(api), api.agreement()]);
  if (!current()) return;
  const contact = agreementResult.status === 'fulfilled' ? agreementResult.value.support_contact : null;
  const support: LegalSection = { title: '联系与协助', paragraphs: [contact
    ? `对服务、费用或资料处理有疑问，或需要协助行使查阅、更正、复制、删除等权利，请联系：${contact}。请说明账号、涉及的项目及请求事项，以便核对处理。`
    : '你可先通过工作区和“我的账号”的设置管理资料及账号。如需进一步协助，请通过平台提供的支持渠道联系，并说明涉及的项目及请求事项。'] };
  const copy = policyResult.status === 'fulfilled' && policyResult.value ? dataPolicyCopy(policyResult.value) : undefined;
  const sections = terms ? termsSections() : privacySections(copy);
  const introduction = terms ? TERMS_INTRODUCTION : PRIVACY_INTRODUCTION;
  shell(frame(`<p class="legal-introduction">${esc(introduction)}</p>` + [...sections, support].map(section).join('')), 'policy');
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
