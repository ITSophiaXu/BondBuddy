import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test';
import { AGREEMENT_TITLE } from '@bondbuddy/contracts';

// Synthetic /api/v1 fixture: exercises the registration UI against the public contract, not a live API.
const origin = process.env.BB_E2E_BASE_URL ?? 'http://127.0.0.1:5173';
const now = '2026-09-25T12:00:00Z';
const terms = 'synthetic-terms-2026-09';
const policy = {"policy_version": "data_policy_m1_v1", "storage_location": "platform_private_cloud", "server_side_processing": true, "model_provider_processing": true, "active_retention": "until_user_deletes", "purge_enabled": true, "deleted_content_purge_days": 30, "orphan_upload_purge_hours": 24, "log_content_retention_days": 180, "backup_retention_days": 30, "pinned_by_active_run": "retained_until_run_ends", "purged_content": ["material_bytes", "parse_evidence_text", "ocr_objects", "parse_cache_objects", "word_artifacts", "prompt_snapshots", "provider_results"], "retained_metadata": ["hashes_and_sizes", "run_and_job_states", "model_call_attempts_and_usage", "audit_and_purge_receipts"]};
type Fixture = { owner: string | null; agreement: 'ok' | 'unset'; next: number | 'network' | null; registered: unknown[]; resets?: unknown[] };
const json = (route: Route, status: number, value?: unknown) => route.fulfill({ status, contentType: 'application/json', body: value === undefined ? '' : JSON.stringify(value) });

async function installApi(context: BrowserContext, state: Fixture) {
  await context.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace('/api/v1', '');
    const method = request.method();
    if (path === '/auth/agreement') return state.agreement === 'ok'
      ? json(route, 200, { terms_version: terms, title: AGREEMENT_TITLE, summary_url_or_path: '/#/data-policy', support_contact: null })
      : json(route, 503, { code: 'CAPABILITY_NOT_READY' });
    if (path === '/auth/register' && method === 'POST') {
      state.registered.push(request.postDataJSON());
      const next = state.next; state.next = null;
      if (next === 'network') return route.abort('failed');
      if (next === 409) return json(route, 409, { code: 'IDEMPOTENCY_CONFLICT' });
      if (next === 422) return json(route, 422, { code: 'AGREEMENT_REQUIRED' });
      if (next === 429) return json(route, 429, { code: 'RATE_LIMITED' });
      state.owner = 'user-new';
      await context.addCookies([{ name: 'bb_session', value: 'synthetic', url: origin, httpOnly: true }, { name: 'bb_csrf', value: 'synthetic-csrf', url: origin }]);
      return json(route, 201, { user_id: state.owner, session_status: 'active', expires_at: now });
    }
    if (path === '/auth/recovery/info') return json(route, 200, { enabled: true, support_contact: 'Synthetic support', link_minutes: 30 });
    if (path === '/auth/recovery/reset' && method === 'POST') {
      (state.resets ??= []).push(request.postDataJSON());
      return json(route, 200, { status: 'password_reset', sessions_revoked: 2 });
    }
    if (path === '/data-policy') return json(route, 200, policy);
    if (!state.owner) return json(route, 401, { code: 'UNAUTHENTICATED' });
    if (path === '/me') return json(route, 200, { user_id: state.owner, session_status: 'active' });
    if (path === '/projects') return json(route, 200, { items: [], page: { next_cursor: null, has_more: false } });
    return json(route, 404, { code: 'NOT_FOUND' });
  });
}
async function fill(page: Page, username = 'Synthetic_New1', password = 'Synthetic-password-123', confirm = password) {
  await page.getByLabel('用户名', { exact: true }).fill(username);
  await page.getByLabel('密码', { exact: true }).fill(password);
  await page.getByLabel('确认密码', { exact: true }).fill(confirm);
}
const submit = (page: Page) => page.getByRole('button', { name: '免费注册，领取5万积分' }).click();

test('login page switches to registration, validates locally and lands logged in with the agreement version', async ({ page, context }) => {
  const state: Fixture = { owner: null, agreement: 'ok', next: null, registered: [] };
  await installApi(context, state);
  await page.goto('/');
  await page.locator('#to-register').click();
  await expect(page.getByRole('heading', { name: '免费注册，领取5万积分' })).toBeVisible();
  await expect(page.getByText('3–32 位，以字母开头，只能包含字母、数字和下划线，不区分大小写。')).toBeVisible();
  await expect(page.locator('body')).not.toContainText(terms);
  await expect(page.locator('#agreement')).not.toContainText('版本');
  await expect(page.getByRole('checkbox')).not.toBeChecked();
  await expect(page.getByRole('link', { name: '《BondBuddy 用户协议》', exact: true })).toHaveAttribute('href', '/#/terms');
  await expect(page.getByRole('link', { name: '《隐私政策》', exact: true })).toHaveAttribute('href', '/#/data-policy');
  await expect(page.locator('#reg-password-help')).toHaveText('8–32 个字符，至少包含英文字母和数字，可使用特殊符号。');
  if (process.env.BB_PASSWORD_EVIDENCE_DIR) {
    for (const viewport of [{width:1280,height:900},{width:390,height:844}]) {
      await page.setViewportSize(viewport);
      await page.screenshot({path:process.env.BB_PASSWORD_EVIDENCE_DIR+'/registration-'+viewport.width+'.png', fullPage:true});
    }
  }
  await expect(page.getByLabel('密码', { exact: true })).toHaveAttribute('aria-describedby', 'reg-password-help');
  await expect(page.getByLabel('密码', { exact: true })).toHaveAttribute('minlength', '8');
  await expect(page.getByLabel('密码', { exact: true })).toHaveAttribute('maxlength', '32');
  await fill(page, '1bad');
  await page.getByRole('checkbox').check();
  await submit(page);
  await expect(page.locator('#login-message')).toContainText('用户名格式不正确');
  for (const password of ['Abc1234', '12345678', 'abcdefgh']) {
    await fill(page, 'Synthetic_New1', password);
    await submit(page);
    await expect(page.locator('#login-message')).toContainText('密码不符合要求');
    expect(state.registered).toHaveLength(0);
  }
  await fill(page, 'Synthetic_New1', 'Synthetic-password-123', 'Synthetic-password-124');
  await submit(page);
  await expect(page.locator('#login-message')).toHaveText('两次输入的密码不一致。');
  await fill(page);
  await page.getByRole('checkbox').uncheck();
  await submit(page);
  await expect(page.locator('#login-message')).toContainText('勾选');
  expect(state.registered).toHaveLength(0);
  await page.getByRole('checkbox').check();
  await submit(page);
  await expect(page.getByRole('heading', { name: '任务进度与结果', exact: true })).toBeVisible();
  expect(state.registered).toEqual([{ username: 'Synthetic_New1', password: 'Synthetic-password-123', accepted_terms_version: terms }]);
});

test('409, 422, 429 and network failures show friendly messages and keep the form', async ({ page, context }) => {
  const state: Fixture = { owner: null, agreement: 'ok', next: null, registered: [] };
  await installApi(context, state);
  await page.goto('/#/register');
  await fill(page); await page.getByRole('checkbox').check();
  for (const [next, text] of [[409, '该用户名已被使用，请换一个用户名。'], [422, '用户协议已更新'], [429, '尝试次数过多'], ['network', '网络连接中断']] as const) {
    state.next = next;
    await submit(page);
    await expect(page.locator('#login-message')).toContainText(text);
    await expect(page.getByLabel('用户名', { exact: true })).toHaveValue('Synthetic_New1');
  }
  await page.getByRole('link', { name: '登录', exact: true }).click();
  await expect(page.getByRole('heading', { name: '登录工作区' })).toBeVisible();
});

test('registration stays closed when no agreement version is configured', async ({ page, context }) => {
  await installApi(context, { owner: null, agreement: 'unset', next: null, registered: [] });
  await page.goto('/#/register');
  await expect(page.locator('#agreement')).toContainText('注册暂未开放');
  await expect(page.getByRole('button', { name: '免费注册，领取5万积分' })).toBeDisabled();
});

test('the agreement link opens the data-policy page without an account', async ({ page, context }) => {
  await installApi(context, { owner: null, agreement: 'ok', next: null, registered: [] });
  await page.goto('/#/data-policy');
  await expect(page.getByRole('heading', { name: '隐私政策' })).toBeVisible();
  await page.getByRole('link', { name: '← 返回登录' }).click();
  await expect(page.getByRole('heading', { name: '登录工作区' })).toBeVisible();
});


test('agreement documents open separately, preserve the form and remain readable on mobile', async ({ page, context }) => {
  await installApi(context, { owner: null, agreement: 'ok', next: null, registered: [] });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('/#/register');
  await fill(page);
  for (const [name, heading] of [['《BondBuddy 用户协议》','用户协议'], ['《隐私政策》','隐私政策']]) {
    const popupPromise = page.waitForEvent('popup');
    await page.getByRole('link', { name, exact: true }).click();
    const popup = await popupPromise;
    await expect(popup.getByRole('heading', { name: heading, exact: true })).toBeVisible();
    await expect(popup.locator('body')).not.toContainText(terms);
    expect(await popup.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await popup.close();
  }
  await expect(page.getByLabel('用户名', { exact: true })).toHaveValue('Synthetic_New1');
  await expect(page.getByRole('checkbox')).not.toBeChecked();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('privacy explains processing and configured deletion periods, and fails without inventing periods', async ({ page, context }) => {
  await installApi(context, { owner: null, agreement: 'ok', next: null, registered: [] });
  await page.goto('/#/data-policy');
  await expect(page.getByRole('heading', { name: '项目资料与 AI 处理' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '材料和数据不用于模型训练' })).toBeVisible();
  await expect(page.locator('main')).toContainText('你的材料和数据不会用于大模型训练。');
  await expect(page.locator('.privacy-summary')).toHaveCount(0);
  for (const text of ['模型服务商', '账号隔离', '30 天', '180 天', '删除与注销']) await expect(page.locator('main')).toContainText(text);
  await page.getByRole('link', { name: '用户协议', exact: true }).click();
  await expect(page.getByRole('heading', { name: '用户协议', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '任务与成果使用' })).toBeVisible();
  await expect(page.locator('main')).toContainText('你的材料和数据不会用于大模型训练。');
  await page.route('**/api/v1/data-policy', route => json(route, 503, { code: 'DATA_UNAVAILABLE' }));
  await page.goto('/#/data-policy');
  await page.reload();
  await expect(page.getByRole('status')).toContainText('暂时无法读取当前保存与清理期限');
  await expect(page.locator('main')).toContainText('模型服务商');
  await expect(page.locator('main')).not.toContainText('30 天');
  await expect(page.locator('main')).toContainText('你的材料和数据不会用于大模型训练。');
});


test('signed-in users can read both documents without losing the account settings entry', async ({page,context}) => {
  await installApi(context, {owner:'user-new',agreement:'ok',next:null,registered:[]});
  await page.goto('/#/terms');
  await expect(page.getByRole('heading',{name:'用户协议',exact:true})).toBeVisible();
  await page.getByRole('link',{name:'隐私政策',exact:true}).click();
  await expect(page.getByRole('heading',{name:'隐私政策',exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:'我的账号',exact:true})).toBeVisible();
});

test('password reset shows the shared requirements and validates before submission', async ({page, context}) => {
  const state: Fixture = {owner:null, agreement:'ok', next:null, registered:[], resets:[]};
  await installApi(context, state);
  const token = 'A'.repeat(43);
  await page.goto('/#/reset/'+token);
  await expect(page.locator('#reset-password-help')).toHaveText('8–32 个字符，至少包含英文字母和数字，可使用特殊符号。');
  await expect(page.getByLabel('新密码', {exact:true})).toHaveAttribute('aria-describedby', 'reset-password-help');
  const submit = page.getByRole('button', {name:'设置新密码并退出旧会话'});
  for (const password of ['Abc1234', '12345678', 'abcdefgh']) {
    await page.getByLabel('新密码', {exact:true}).fill(password);
    await page.getByLabel('再次输入新密码').fill(password);
    await submit.click();
    await expect(page.locator('#recovery-public-message')).toContainText('新密码不符合要求');
    expect(state.resets).toHaveLength(0);
  }
  await page.getByLabel('新密码', {exact:true}).fill('Abc12345');
  await page.getByLabel('再次输入新密码').fill('Abc12345');
  await submit.click();
  await expect(page.getByRole('heading', {name:'登录工作区'})).toBeVisible();
  expect(state.resets).toEqual([{token, new_password:'Abc12345'}]);
});
