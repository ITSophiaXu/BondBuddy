import { taskPage } from './collection-fixtures';
import { readFile, mkdir } from 'node:fs/promises';
import { expect, test, type Page, type Route } from '@playwright/test';
import type { Dto } from '../src/api';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { createHash } from 'node:crypto';

// Synthetic HTTP fixtures test browser behavior, not DOCX generation or Office compatibility.
const now = '2026-09-26T02:00:00Z';
const projectId = 'synthetic-word-project';
const runId = 'synthetic-successful-run';
const filenames = {revision:'合成成果项目_募集书修订版_V2_20260926.docx',clean:'合成成果项目_募集书清洁版_V2_20260926.docx',baseline:'合成成果项目_募集书基线版_V2_20260926.docx'};
const ids = { revision: 'word-revision', clean: 'word-clean', baseline: 'word-baseline' };
const mediaType = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const bytes = Buffer.from('synthetic Word download bytes');
const project: Dto<'ProjectResponse'> = { project_id: projectId, draft_revision: 4, input_revision: 3, input_hash: 'a'.repeat(64),
  name: '合成成果项目', kind: 'update', issuer_name: '合成发行人', market: 'sse', offering: 'private', updated_at: now };
const run: Dto<'RunResponse'> = { run_id: runId, execution_request_id: 'synthetic-execution', project_id: projectId,
  input_revision: 2, input_hash: 'b'.repeat(64), channel: 'production', test_grant_id: null, uncovered_items: [], state: 'succeeded', stage: 'completed', event_cursor: 5,
  billing_mode: 'platform_trial', reservation_id: null, artifact_id: ids.revision, prompt_snapshot_ref: 'private-snapshot', updated_at: now };
const summary: NonNullable<Dto<'ArtifactResponse'>['word_delivery']> = {
  variant: 'revision', revision_artifact_id: ids.revision, clean_artifact_id: ids.clean, baseline_artifact_id: ids.baseline,
  writer_version: 'bondbuddy-word-delivery-1.0.0', source_sha256: 'c'.repeat(64), baseline_hash: 'd'.repeat(64),
  effective_baseline_sha256: 'e'.repeat(64), plan_hash: 'f'.repeat(64), replacements: 2, columns: 1,
  pending_review_count: 1, pending_review: [{ record_id: 'paragraph-42', message: '待人工确认：请补充授信截至日 <img src=x onerror="window.bad=true">' }]
};
type State = {
  calls: { method: string; path: string }[]; metadataReads: Record<string, number>; grants: string[];
  metadataStatus: number; downloadStatus: number; loggedOut: boolean; missingSummary: boolean;
  changedRun: boolean; runState: Dto<'RunResponse'>['state']; urlOverride?: string; wrongMediaType: boolean;
  pendingCount?: number; pendingItems?: typeof summary.pending_review;
  downloadBody?: Buffer;
  moreProjects?: boolean;
  generatedPair?: boolean;
  authoringSummary?: string[];
  firstDraftAlias?: boolean;
  deliveryOverride?: Partial<NonNullable<Dto<'ArtifactResponse'>['word_delivery']>>;
  artifactVersion?: number;
  metadataSha256?: string;
};
const state = (): State => ({ calls: [], metadataReads: {}, grants: [], metadataStatus: 200, downloadStatus: 200,
  loggedOut: false, missingSummary: false, changedRun: false, runState: 'succeeded', wrongMediaType: false });
const json = (route: Route, status: number, body: unknown) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

async function installApi(page: Page, data: State) {
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace('/api/v1', '');
    data.calls.push({ method: route.request().method(), path });
    if (path === '/auth/logout') { data.loggedOut = true; return route.fulfill({ status: 204 }); }
    if (path === '/auth/refresh' || data.loggedOut) return json(route, 401, { code: 'UNAUTHENTICATED' });
    if (path === '/me') return json(route, 200, { user_id: 'synthetic-owner', session_status: 'active' });
    if (path === '/projects') return json(route, 200, { items: [{ ...project, status: 'failed', latest_run: { run_id: 'newer-failed-run', state: 'failed', updated_at: now },
      latest_artifact: { artifact_id: ids.revision, run_id: runId, version: 1, created_at: now } }],
      page: { next_cursor: data.moreProjects && !url.searchParams.has('cursor') ? 'synthetic-next' : null, has_more: !!data.moreProjects && !url.searchParams.has('cursor') } });
    if(path===`/projects/${projectId}/tasks`)return json(route,200,taskPage(projectId,[run]));
    if(path===`/projects/${projectId}/files`)return json(route,200,{project_id:projectId,items:[{file_id:ids.revision,file_key:'revision',project_id:projectId,source:'artifact',filename:filenames.revision,version:1,display_version:2,sha256:createHash('sha256').update(bytes).digest('hex'),created_at:now,folder:'2',run_id:runId,current:false,latest:true,version_count:1}]});
    if (path === `/projects/${projectId}`) return json(route, 200, project);
    if (path === `/runs/${runId}`) return json(route, 200, { ...run, state: data.runState });
    const match = path.match(/^\/artifacts\/([^/]+)(\/download)?$/);
    if (match) {
      const id = match[1];
      const variant = (Object.keys(ids) as (keyof typeof ids)[]).find(key => ids[key] === id);
      if (!variant) return json(route, 404, { code: 'NOT_FOUND' });
      if (match[2]) {
        data.grants.push(url.searchParams.get('grant') ?? '');
        if (![200, 206].includes(data.downloadStatus)) return json(route, data.downloadStatus, { code: data.downloadStatus === 404 ? 'NOT_FOUND' : 'DATA_UNAVAILABLE' });
        return route.fulfill({ status: data.downloadStatus, contentType: data.wrongMediaType ? 'text/html' : mediaType, body: data.downloadBody ?? bytes });
      }
      data.metadataReads[id] = (data.metadataReads[id] ?? 0) + 1;
      if (data.metadataStatus !== 200) return json(route, data.metadataStatus, { code: data.metadataStatus === 404 ? 'NOT_FOUND' : 'DATA_UNAVAILABLE' });
      const artifact: Dto<'ArtifactResponse'> = { filename:filenames[variant],display_version:2,artifact_id: id, run_id: data.changedRun ? 'other-run' : runId, version: data.artifactVersion ?? 1,
        media_type: mediaType, sha256: data.metadataSha256 ?? createHash('sha256').update(bytes).digest('hex'), quality_status: 'passed', delivery_status: 'available',
        download_url: data.urlOverride ?? `/api/v1/artifacts/${id}/download?grant=fresh-${data.metadataReads[id]}`,
        expires_at: '2026-09-26T02:05:00Z',
        ...(data.missingSummary ? {} : { word_delivery: { ...summary, variant,
          pending_review_count: data.pendingCount ?? summary.pending_review_count, pending_review: data.pendingItems ?? summary.pending_review,
          ...(data.generatedPair ? {writer_version:'bondbuddy-file-word-1.0.0' as const,baseline_artifact_id:undefined,delivery_policy:'generated_pair_v1' as const,content_review:'not_performed' as const,replacements:null,columns:null,pending_review_count:null,pending_review:[]} : {}),
          ...(data.firstDraftAlias ? {baseline_kind:'none' as const,revision_artifact_id:ids.revision,clean_artifact_id:ids.revision,source_sha256:null,baseline_hash:null,effective_baseline_sha256:null,plan_hash:null} : {}),
          authoring_summary:data.authoringSummary,...data.deliveryOverride } }) };
      return json(route, 200, artifact);
    }
    return json(route, 404, { code: 'NOT_FOUND' });
  });
}

test('completed project shows checked summary and downloads in the continuous workspace', async ({ page }) => {
  const data = state(); data.pendingItems = [{record_id:'paragraph-42',message:'待人工确认：请补充授信截至日及证明材料。'}];
  await installApi(page,data);
  await page.route('**/api/v1/projects?*', route => json(route,200,{items:[{...project,latest_run:{run_id:runId,state:'succeeded',updated_at:now},latest_artifact:{artifact_id:ids.revision,run_id:runId,version:1,created_at:now}}],page:{next_cursor:null,has_more:false}}));
  await page.route(`**/api/v1/projects/${projectId}/input-revisions/3`, route => json(route,404,{code:'NOT_FOUND'}));
  // Existing project fixture has no saved input; run discovery still uses the real list/read API sequence.
  await page.route(`**/api/v1/projects/${projectId}`, route => json(route,200,{...project,input_revision:null,input_hash:null}));
  await page.route(`**/api/v1/projects/${projectId}/events?*`, route => json(route,200,{items:[],next_cursor:null}));
  await page.route(`**/api/v1/runs/${runId}/events?*`, route => json(route,200,{items:[],next_cursor:null}));
  await page.goto(`/#/projects/${projectId}`);
  await expect(page.locator('#execution-progress')).toContainText('已生成');
  await expect(page.locator('#execution-delivery')).toContainText('工作稿已生成，含待人工确认事项');
  await expect(page.locator('.project-cowork')).toBeHidden();
  await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeInViewport();
  await expect(page.locator('.artifact-files article').first()).toContainText('清洁版');
  await expect(page.locator('.artifact-file').first().locator('h3')).toBeVisible();
  await expect(page.locator('.artifact-file').first()).toContainText('适合通读和继续编辑');
  await expect(page.locator('.task-progress [aria-current=step]')).toContainText('可下载');
  const sizes=await page.evaluate(()=>['#project-materials-details>summary','#artifact-downloads','#artifact-summary'].map(selector=>getComputedStyle(document.querySelector(selector)!).fontSize));
  expect(new Set(sizes).size).toBe(1);
  await page.evaluate(()=>scrollTo(0,0));
  await page.waitForTimeout(500);
  expect(await page.evaluate(()=>scrollY)).toBe(0);
  await page.reload();
  await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeInViewport();
  await page.setViewportSize({width:1440,height:960}); await page.evaluate(()=>scrollTo(0,0));
  await page.screenshot({path:join(tmpdir(),'bb361-completed-desktop.png'),fullPage:true});
  const download=page.waitForEvent('download'); await page.getByRole('button',{name:'下载修订版',exact:true}).click();
  expect(await (await download).failure()).toBeNull();
  expect(data.calls.every(call=>call.method==='GET')).toBe(true);
  await page.setViewportSize({width:390,height:844}); await page.evaluate(()=>scrollTo(0,0));
  await page.reload();
  await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeInViewport();
  await page.screenshot({path:join(tmpdir(),'bb361-completed-mobile.png'),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
});

test('latest failed run preserves access to successful Word summary and both user deliverables', async ({ page }) => {
  const data = state(); await installApi(page, data);
  await page.goto('/#tasks');
  await page.locator('[data-tasks]').click();
  await page.locator('.collection-task').getByRole('link',{name:'查看结果'}).click();
  await expect(page.getByRole('heading', { name: '工作稿已生成，含待人工确认事项' })).toBeVisible();
  await expect(page.locator('.artifact-review')).toContainText(summary.pending_review[0].message);
  await expect(page.locator('.artifact-review img')).toHaveCount(0);
  await expect(page.locator('.page-heading')).toContainText('第 2 版');
  await expect(page.getByRole('button', { name: /^下载/ })).toHaveCount(2);
  for (const [variant, label] of [['revision', '修订版'], ['clean', '清洁版']] as const) {
    const downloaded = page.waitForEvent('download');
    await page.getByRole('button', { name: `下载${label}`, exact: true }).click();
    const download = await downloaded;
    expect(download.suggestedFilename()).toBe(filenames[variant]);
    await expect(page.locator('.artifact-filename')).toHaveCount(0);
    expect(await download.failure()).toBeNull();
    const stream = await download.createReadStream();
    const chunks: Buffer[] = []; for await (const chunk of stream!) chunks.push(Buffer.from(chunk));
    expect(Buffer.concat(chunks)).toEqual(bytes);
    expect(data.calls.some(call => call.path === `/artifacts/${ids[variant]}/download`)).toBe(true);
  }
  await page.reload();
  await expect(page.getByRole('heading', { name: '待人工确认（1 项）' })).toBeVisible();
  expect(data.calls.every(call => call.method === 'GET')).toBe(true);
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length }))).toEqual({ local: 0, session: 0 });
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.screenshot({ path: join(tmpdir(), 'bondbuddy-word-results-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: join(tmpdir(), 'bondbuddy-word-results-mobile.png'), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
});

for (const status of [404, 503]) {
  test(`download ${status} stays retryable and obtains a fresh grant`, async ({ page }) => {
    const data = state(); await installApi(page, data);
    await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeVisible();
    data.downloadStatus = status;
    await page.getByRole('button', { name: '下载修订版', exact: true }).click();
    await expect(page.locator('[data-download-status="1"]')).toContainText(status === 404 ? '成果或下载授权不可用' : '校验未通过');
    await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeEnabled();
    data.downloadStatus = 200;
    const downloaded = page.waitForEvent('download');
    await page.getByRole('button', { name: '下载修订版', exact: true }).click(); await downloaded;
    expect(data.grants).toEqual(['fresh-2', 'fresh-3']);
    expect(data.calls.every(call => call.method === 'GET')).toBe(true);
  });
  test(`metadata ${status} hides summary until re-read succeeds`, async ({ page }) => {
    const data = state(); data.metadataStatus = status; await installApi(page, data);
    await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('heading', { name: '成果暂时无法打开' })).toBeVisible();
    await expect(page.getByRole('button', { name: /^下载/ })).toHaveCount(0);
    data.metadataStatus = 200;
    await page.getByRole('button', { name: '重新读取成果' }).click();
    await expect(page.getByRole('button', { name: '下载清洁版', exact: true })).toBeVisible();
  });
}

test('generated pair offers both downloads without baseline or content-check claims',async({page})=>{
  const data=state();data.generatedPair=true;await installApi(page,data);
  await page.goto('/#/artifacts/word-revision');
  await expect(page.getByText('修订版和清洁版已生成，可以下载。',{exact:true})).toBeVisible();
  await expect(page.getByText(/文件已通过服务端交付检查/)).toHaveCount(0);
  await expect(page.locator('.artifact-review')).toHaveCount(0);
  await expect(page.getByText(/null 处|0 处替换/)).toHaveCount(0);
  for(const label of ['修订版','清洁版']){
    const pending=page.waitForEvent('download');
    await page.getByRole('button',{name:`下载${label}`,exact:true}).click();
    expect(await(await pending).failure()).toBeNull();
  }
  expect(data.calls.every(c=>c.method==='GET')).toBe(true);
  await page.setViewportSize({width:1440,height:960});
  await page.screenshot({path:join(tmpdir(),'bondbuddy-generated-pair-desktop.png'),fullPage:true});
});

for (const viewport of [{width:1440,height:960},{width:390,height:844}]) {
  test(`first-draft shared artifact downloads as clean and revision with fresh grants at ${viewport.width}px`,async({page})=>{
    const data=state();data.generatedPair=true;data.firstDraftAlias=true;
    const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    await page.setViewportSize(viewport);await installApi(page,data);
    await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('heading',{name:'下载募集书',exact:true})).toBeVisible();
    await expect(page.getByText('本次为首次编制，没有历史修订对照。',{exact:true})).toBeVisible();
    for (const [variant,label] of [['clean','清洁版'],['revision','修订版']] as const) {
      const pending=page.waitForEvent('download');
      await page.getByRole('button',{name:`下载${label}`,exact:true}).click();
      const downloaded=await pending;
      expect(downloaded.suggestedFilename()).toBe(filenames[variant]);
      expect(await downloaded.failure()).toBeNull();
      const chunks:Buffer[]=[];for await (const chunk of (await downloaded.createReadStream())!)chunks.push(Buffer.from(chunk));
      expect(Buffer.concat(chunks)).toEqual(bytes);
    }
    expect(data.grants).toEqual(['fresh-2','fresh-3']);
    expect(data.calls.filter(call=>call.path.endsWith('/download')).map(call=>call.path)).toEqual([
      `/artifacts/${ids.revision}/download`,`/artifacts/${ids.revision}/download`]);
    expect(data.calls.every(call=>call.method==='GET')).toBe(true);
    await expect(page.locator('vite-error-overlay')).toHaveCount(0);expect(errors).toEqual([]);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
    const evidence=process.env.BB_E2E_EVIDENCE_DIR??tmpdir();await mkdir(evidence,{recursive:true});
    await page.screenshot({path:join(evidence,`bondbuddy-first-draft-download-${viewport.width}.png`),fullPage:true});
  });
}

for (const scenario of ['distinct pair wrong variant','shared pair with source baseline','missing initial baseline kind',
  'fresh baseline kind changed','wrong baseline variant','changed clean pair','changed revision pair','changed run','changed version','changed hash'] as const) {
  test(`first-draft clean download refuses ${scenario} before reading bytes`,async({page})=>{
    const data=state();data.generatedPair=true;data.firstDraftAlias=scenario!=='distinct pair wrong variant';
    if(scenario==='shared pair with source baseline')data.deliveryOverride={baseline_kind:'uploaded_source'};
    if(scenario==='missing initial baseline kind')data.deliveryOverride={baseline_kind:undefined};
    await installApi(page,data);let downloads=0;page.on('download',()=>downloads++);
    await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeVisible();
    if(scenario==='distinct pair wrong variant')data.deliveryOverride={variant:'revision',baseline_kind:'none'};
    if(scenario==='fresh baseline kind changed')data.deliveryOverride={baseline_kind:'uploaded_source'};
    if(scenario==='wrong baseline variant')data.deliveryOverride={variant:'baseline'};
    if(scenario==='changed clean pair')data.deliveryOverride={clean_artifact_id:ids.clean};
    if(scenario==='changed revision pair')data.deliveryOverride={revision_artifact_id:'another-revision'};
    if(scenario==='changed run')data.changedRun=true;
    if(scenario==='changed version')data.artifactVersion=2;
    if(scenario==='changed hash')data.metadataSha256='0'.repeat(64);
    await page.getByRole('button',{name:'下载清洁版',exact:true}).click();
    await expect(page.locator('[data-download-status="0"]')).toContainText('校验未通过');
    await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeEnabled();
    expect(downloads).toBe(0);expect(data.grants).toEqual([]);
  });
}

for (const scenario of ['expired grant','corrupt bytes'] as const) {
  test(`first-draft clean alias still rejects ${scenario} and retries with a fresh grant`,async({page})=>{
    const data=state();data.generatedPair=true;data.firstDraftAlias=true;
    await installApi(page,data);let downloads=0;page.on('download',()=>downloads++);
    await page.goto('/#/artifacts/word-revision');
    if(scenario==='expired grant')data.downloadStatus=404;
    else data.downloadBody=Buffer.from('corrupt synthetic Word download');
    await page.getByRole('button',{name:'下载清洁版',exact:true}).click();
    await expect(page.locator('[data-download-status="0"]')).toContainText(scenario==='expired grant'?'成果或下载授权不可用':'校验未通过');
    expect(downloads).toBe(0);
    data.downloadStatus=200;data.downloadBody=undefined;
    const pending=page.waitForEvent('download');
    await page.getByRole('button',{name:'下载清洁版',exact:true}).click();
    const downloaded=await pending;expect(downloaded.suggestedFilename()).toBe(filenames.clean);
    expect(await downloaded.failure()).toBeNull();expect(data.grants).toEqual(['fresh-2','fresh-3']);
  });
}

test('artifact query keeps the original project navigation and uses the actual artifact id',async({page})=>{
  const data=state();await installApi(page,data);
  await page.goto('/#/artifacts/word-revision?return_project=original-collection');
  await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeVisible();
  await expect(page.locator('.back-link')).toHaveAttribute('href','#/projects/original-collection/files');
  await expect(page.locator('.project-context a')).toHaveAttribute('href','#/projects/original-collection/files');
  const next=page.getByRole('link',{name:'检查文件一致性',exact:true});
  await expect(next).toHaveAttribute('href',new RegExp('project='+projectId+'&return_project=original-collection'));
  expect(data.calls.some(c=>c.path==='/artifacts/word-revision')).toBe(true);
  expect(data.calls.every(c=>!c.path.includes('return_project'))).toBe(true);
});

test('legacy metadata has a generic download and never invents a clean version or verified facts', async ({ page }) => {
  const data = state(); data.missingSummary = true; await installApi(page, data);
  await page.goto('/#/artifacts/word-revision');
  await expect(page.getByRole('button', { name: '下载Word 成果' })).toBeVisible();
  await expect(page.getByText('此历史成果未提供变更摘要或待确认清单，请核对文档内容。')).toBeVisible();
  await expect(page.getByRole('button', { name: /^下载/ })).toHaveCount(1);
});

test('missing pending details remain explicitly unresolved', async ({ page }) => {
  const data = state(); data.pendingCount = 2; data.pendingItems = []; await installApi(page, data);
  await page.goto('/#/artifacts/word-revision');
  await expect(page.getByRole('heading', { name: '待人工确认（2 项）' })).toBeVisible();
  await expect(page.getByText('部分待确认详情尚未提供，请核对 Word 内的标记与批注。')).toBeVisible();
});

test('a run that is not succeeded cannot display delivery success', async ({ page }) => {
  const data = state(); data.runState = 'delivering'; await installApi(page, data);
  await page.goto('/#/artifacts/word-revision');
  await expect(page.getByRole('heading', { name: '成果暂时无法打开' })).toBeVisible();
  await expect(page.getByRole('button', { name: /^下载/ })).toHaveCount(0);
});

test('session expiry during download clears private content', async ({ page }) => {
  const data = state(); await installApi(page, data);
  await page.goto('/#/artifacts/word-revision');
  await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeVisible();
  data.loggedOut = true;
  await page.getByRole('button', { name: '下载修订版', exact: true }).click();
  await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible();
  await expect(page.getByText('合成成果项目')).toHaveCount(0);
  await expect(page.locator('.artifact-review')).toHaveCount(0);
  expect(data.grants).toEqual([]);
});

for (const scenario of ['external URL', 'wrong artifact URL', 'HTML bytes', 'changed run'] as const) {
  test(`refuses ${scenario} without starting a download`, async ({ page }) => {
    const data = state(); await installApi(page, data);
    let downloads = 0; page.on('download', () => downloads++);
    await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeVisible();
    if (scenario === 'external URL') data.urlOverride = 'https://example.invalid/file.docx';
    if (scenario === 'wrong artifact URL') data.urlOverride = '/api/v1/artifacts/other/download?grant=wrong';
    if (scenario === 'HTML bytes') data.wrongMediaType = true;
    if (scenario === 'changed run') data.changedRun = true;
    await page.getByRole('button', { name: '下载修订版', exact: true }).click();
    await expect(page.locator('[data-download-status="1"]')).toContainText('校验未通过');
    expect(downloads).toBe(0);
    if (scenario !== 'HTML bytes') expect(data.grants).toEqual([]);
  });
}

test('navigation cancels an in-flight download and suppresses late completion', async ({ page }) => {
  const data = state(); await installApi(page, data);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let started!: () => void;
  const requested = new Promise<void>(resolve => { started = resolve; });
  await page.route('**/api/v1/artifacts/word-revision/download?*', async route => {
    started(); await pending;
    await route.fulfill({ status: 200, contentType: mediaType, body: bytes }).catch(() => {});
  });
  let downloads = 0; page.on('download', () => downloads++);
  await page.goto('/#/artifacts/word-revision');
  await page.getByRole('button', { name: '下载修订版', exact: true }).click(); await requested;
  await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeDisabled();
  await page.evaluate(() => { location.hash = '/'; });
  await expect(page.getByRole('heading', { name: '任务进度与结果', exact: true })).toBeVisible();
  release();
  await expect(page.locator('.artifact-review')).toHaveCount(0);
  expect(downloads).toBe(0);
});

for (const scenario of ['same-length corruption', 'truncated body', 'partial response'] as const) {
  test(`refuses ${scenario} and retries the same artifact without a new task`, async ({ page }) => {
    const data = state(); await installApi(page, data);
    let downloads = 0; page.on('download', () => downloads++);
    await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeVisible();
    if (scenario === 'same-length corruption') {
      data.downloadBody = Buffer.from(bytes);
      data.downloadBody[0] ^= 1;
    }
    if (scenario === 'truncated body') data.downloadBody = bytes.subarray(0, bytes.length - 1);
    // Even a 206 carrying the expected bytes is not a complete-download response.
    if (scenario === 'partial response') data.downloadStatus = 206;
    await page.getByRole('button', { name: '下载修订版', exact: true }).click();
    await expect(page.locator('[data-download-status="1"]')).toContainText('校验未通过');
    expect(downloads).toBe(0);
    await expect(page.getByRole('button', { name: '下载修订版', exact: true })).toBeEnabled();
    data.downloadBody = undefined; data.downloadStatus = 200;
    const downloaded = page.waitForEvent('download');
    await page.getByRole('button', { name: '下载修订版', exact: true }).click();
    expect(await (await downloaded).failure()).toBeNull();
    expect(data.grants).toEqual(['fresh-2', 'fresh-3']);
    expect(data.calls.every(call => call.method === 'GET')).toBe(true);
  });
}

for (const scenario of ['corrupt bytes', 'partial response', 'unavailable bytes'] as const) {
  test(`project-files download refuses ${scenario} and retries with a fresh grant`, async ({ page }) => {
    const data = state(); await installApi(page, data);
    let downloads = 0; page.on('download', () => downloads++);
    await page.goto('/#/projects/'+projectId+'/files');
    if (scenario === 'corrupt bytes') data.downloadBody = Buffer.from('corrupt synthetic document');
    if (scenario === 'partial response') data.downloadStatus = 206;
    if (scenario === 'unavailable bytes') data.downloadStatus = 503;
    const button = page.getByRole('button', { name: '下载', exact:true });
    await button.click();
    await expect(page.locator('#file-action-status')).toContainText('校验未通过');
    expect(downloads).toBe(0);
    await expect(button).toBeEnabled();
    data.downloadBody = undefined; data.downloadStatus = 200;
    const downloaded = page.waitForEvent('download');
    await button.click();
    const download = await downloaded;
    expect(await download.failure()).toBeNull();
    expect(download.suggestedFilename()).toBe(filenames.revision);
    expect(data.grants).toEqual(['fresh-1', 'fresh-2']);
    expect(data.calls.every(call => call.method === 'GET')).toBe(true);
    await expect(page).toHaveURL(/\/files$/);
  });
}

for (const scenario of ['changed run', 'unfinished run'] as const) {
  test(`project-files download rejects ${scenario} before reading file bytes`, async ({ page }) => {
    const data = state(); await installApi(page, data);
    if (scenario === 'changed run') data.changedRun = true;
    if (scenario === 'unfinished run') data.runState = 'delivering';
    await page.goto('/#/projects/'+projectId+'/files');
    await page.getByRole('button', { name: '下载', exact:true }).click();
    await expect(page.locator('#file-action-status')).toContainText('校验未通过');
    expect(data.grants).toEqual([]);
  });
}

for (const action of ['navigate', 'switch account'] as const) {
  test(`project-files download is cancelled on ${action}`, async ({ page }) => {
    const data = state(); await installApi(page, data);
    await page.addInitScript(() => {
      const originalFetch = window.fetch.bind(window);
      Object.assign(window, { downloadAborted: false });
      window.fetch = (input, init) => {
        if (String(input).includes('/download?')) init?.signal?.addEventListener('abort', () => Object.assign(window, { downloadAborted: true }));
        return originalFetch(input, init);
      };
    });
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    let started!: () => void;
    const requested = new Promise<void>(resolve => { started = resolve; });
    await page.route('**/api/v1/artifacts/word-revision/download?*', async route => {
      started(); await pending;
      await route.fulfill({ status: 200, contentType: mediaType, body: bytes }).catch(() => {});
    });
    let downloads = 0; page.on('download', () => downloads++);
    await page.goto('/#/projects/'+projectId+'/files');
    await page.getByRole('button', { name: '下载', exact:true }).click(); await requested;
    await expect(page.getByRole('button', { name: '下载', exact:true })).toBeDisabled();
    if (action === 'navigate') {
      await page.getByRole('link', { name: '← 返回任务进度与结果' }).click();
      await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();
    } else {
      await page.evaluate(() => { const channel = new BroadcastChannel('bondbuddy-session'); channel.postMessage('changed'); channel.close(); });
      await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible();
      await expect(page.getByText('合成成果项目')).toHaveCount(0);
    }
    await expect.poll(() => page.evaluate(() => Reflect.get(window, 'downloadAborted'))).toBe(true);
    release();
    expect(downloads).toBe(0);
  });
}

test('project-files refresh keeps a pending download disabled and releases it once complete', async ({ page }) => {
  const data = state(); data.moreProjects = true; await installApi(page, data);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let started!: () => void;
  const requested = new Promise<void>(resolve => { started = resolve; });
  let byteRequests = 0;
  await page.route('**/api/v1/artifacts/word-revision/download?*', async route => {
    byteRequests++; started(); await pending;
    await route.fulfill({ status: 200, contentType: mediaType, body: bytes });
  });
  await page.goto('/#/projects/'+projectId+'/files');
  const button = page.getByRole('button', { name: '下载', exact:true });
  await button.click(); await requested;
  await page.getByRole('button', { name: '刷新文件', exact: true }).click();
  await expect(button).toBeDisabled();
  const downloaded = page.waitForEvent('download');
  release();
  expect(await (await downloaded).failure()).toBeNull();
  await expect(button).toBeEnabled();
  expect(byteRequests).toBe(1);
  expect(data.metadataReads[ids.revision]).toBe(1);
});


test('download filenames stay canonical after reload without displaying technical names',async({page})=>{
  const data=state();data.pendingItems=[{record_id:'paragraph-42',message:'请补充授信截至日及证明材料。'}];await installApi(page,data);
  for(const viewport of [{width:1440,height:960},{width:390,height:844}]){
    await page.setViewportSize(viewport);
    const evidence=process.env.BB_FILENAME_EVIDENCE_DIR;
    if(evidence){await mkdir(evidence,{recursive:true});await page.setContent(await readFile('../../product-prototype/public/result-filenames.html','utf8'));await page.screenshot({path:join(evidence,`prototype-${viewport.width}.png`)});}
    await page.goto('/?evidence='+viewport.width+'#/artifacts/word-revision');await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeVisible();
    await page.locator('#artifact-downloads').evaluate(el=>el.scrollIntoView({block:'start'}));
    await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toBeInViewport();
    if(evidence)await page.screenshot({path:join(evidence,`implementation-${viewport.width}.png`)});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
  }
  await page.reload();await expect(page.locator('.artifact-filename')).toHaveCount(0);
  const first=page.waitForEvent('download');await page.getByRole('button',{name:'下载修订版',exact:true}).click();expect((await first).suggestedFilename()).toBe(filenames.revision);
  await page.goto('/#/projects/'+projectId+'/files');const second=page.waitForEvent('download');await page.getByRole('button',{name:'下载',exact:true}).click();expect((await second).suggestedFilename()).toBe(filenames.revision);
  expect(data.calls.every(call=>call.method==='GET')).toBe(true);
});

test('readable delivery notes, clean-first cards and hidden diagnostics on desktop and mobile',async({page,context})=>{
  const data=state();data.generatedPair=true;
  data.authoringSummary=['# 募集说明书 Word 交付说明\n\n**基线与范围。**本轮依据原募集书更新至2026年中期。\n\n**已经更新。**已更新正文、财务表格及风险提示，并同步核对封面、重大事项、释义及各章节引用的一致性。财务部分包括资产负债、利润、现金流量及主要财务指标，按同一报告期和单位呈现；需要补充资料或人工确认的事项在下方单独列明。历史事实及原稿中仍然适用的内容予以保留，便于结合修订版逐项检查。\n\n**缺材料未更新或尚待核实。**缺少本期授权文件，发行条款仍待人工确认。\n\n**知识、核对与局限。**未进行页面视觉检查，不代表已完成专业审核。'];
  await installApi(page,data);
  for(const viewport of [{width:1920,height:1080},{width:1440,height:960},{width:390,height:844}]){
    await page.setViewportSize(viewport);await page.goto('/#/artifacts/word-revision');
    await expect(page.getByRole('heading',{name:'本次更新范围',exact:true})).toBeVisible();
    await expect(page.locator('.authoring-summary')).toContainText('发行条款仍待人工确认');
    await expect(page.locator('.authoring-summary')).toContainText('不代表已完成专业审核');
    await expect(page.locator('.authoring-summary')).not.toContainText('**');
    const unusedWidth=await page.locator('.authoring-summary').evaluate(el=>{
      const parent=el.parentElement!,style=getComputedStyle(parent);
      return parent.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight)-el.getBoundingClientRect().width;
    });
    expect(Math.abs(unusedWidth)).toBeLessThanOrEqual(1);
    await expect(page.locator('main')).not.toContainText('来源与版本核对');
    await expect(page.locator('main')).not.toContainText('SHA-256');
    await expect(page.locator('main')).not.toContainText('下载已有文件不会发起新任务');
    await expect(page.locator('main')).not.toContainText(filenames.revision);
    await expect(page.locator('.artifact-files .button').first()).toHaveText('下载清洁版');
    await expect(page.locator('.artifact-files .button').first()).toHaveClass(/primary/);
    await expect(page.locator('.artifact-files article').nth(1)).toContainText('保留本轮新增、删除和修改痕迹');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    const evidence=process.env.BB_RESULTS_EVIDENCE;
    if(evidence){
      await mkdir(evidence,{recursive:true});
      await page.screenshot({path:join(evidence,`implementation-${viewport.width}.png`),fullPage:true});
      const panel=page.locator('.artifact-download-panel'),width=(await panel.boundingBox())!.width;
      await panel.screenshot({path:join(evidence,`implementation-downloads-${viewport.width}.png`)});
      await page.locator('section[aria-labelledby="authoring-summary-title"]').screenshot({path:join(evidence,`implementation-summary-${viewport.width}.png`)});
      const prototype=await context.newPage();await prototype.setViewportSize(viewport);
      await prototype.setContent(await readFile('../../product-prototype/public/authoring-results.html','utf8'));
      await prototype.locator('main').evaluate((el,w)=>(el as HTMLElement).style.width=w+'px',width);
      await prototype.locator('.downloads').screenshot({path:join(evidence,`prototype-downloads-${viewport.width}.png`)});
      await prototype.locator('.summary').screenshot({path:join(evidence,`prototype-summary-${viewport.width}.png`)});
      await prototype.close();
    }
  }
  expect(data.calls.every(c=>c.method==='GET')).toBe(true);
});

test('new update result offers only the canonical revision and downloads no clean artifact',async({page})=>{
  const data=state();data.deliveryOverride={delivery_policy:'generated_revision_v1',clean_artifact_id:undefined,baseline_artifact_id:undefined};
  await installApi(page,data);
  await page.goto(`/#/artifacts/${ids.revision}`);
  await expect(page.getByRole('button',{name:'下载修订版',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'下载清洁版',exact:true})).toHaveCount(0);
  await expect(page.getByText('修订稿已生成，可以下载。',{exact:true})).toBeVisible();
  const download=page.waitForEvent('download');
  await page.getByRole('button',{name:'下载修订版',exact:true}).click();
  await download;
  expect(data.metadataReads[ids.clean]??0).toBe(0);
});

test('downloadable working draft displays financial mismatch separately from user acceptance',async({page})=>{
  const data=state();data.deliveryOverride={
    financial_delivery:{version:'financial-delivery-v1',file_availability:'available',financial_status:'mismatch',
      artifact_sha256:createHash('sha256').update(bytes).digest('hex'),audit_bound:true,user_acceptance:'not_recorded'},
    direct_checks:{page_check:{version:'direct-docx-page-v1',status:'passed',baseline_pages:10,result_pages:10,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'},
      financial_check:{version:'direct-financial-v1',status:'mismatch',compared:2,issues:[{code:'FINANCIAL_WRONG',position_id:'synthetic-position',metric:'长期借款',reason:'same_basis_source_disagrees'}],unchecked:[]}}
  };
  await installApi(page,data);await page.goto(`/#/artifacts/${ids.revision}`);
  await expect(page.getByText(/文件：可下载；财务核对：存在不一致，须逐项处理；用户验收：未记录/)).toBeVisible();
  await expect(page.getByRole('button',{name:'下载修订版',exact:true})).toBeVisible();
  for(const viewport of [{width:1440,height:960},{width:390,height:844}]){
    await page.setViewportSize(viewport);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    if(process.env.BB_RESULTS_EVIDENCE){await mkdir(process.env.BB_RESULTS_EVIDENCE,{recursive:true});await page.screenshot({path:join(process.env.BB_RESULTS_EVIDENCE,`financial-status-${viewport.width}.png`),fullPage:true});}
  }
});
