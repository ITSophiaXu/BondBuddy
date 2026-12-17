import {test, expect} from '@playwright/test';
import {fixture, install, projectId, ownerId, checkId, historicalRounds, writes} from './integrity-continuation-fixtures';

const retired = ['credit-china', 'execution-dishonest', 'execution-debtor', 'execution-restriction'];
const route = `/#integrity?project=${projectId}`;

for (const source of ['server', 'local'] as const) test(`${source} saved selections drop retired sites and keep other legacy scope`, async ({page}) => {
  const state = fixture();
  const draft = {...state.workspace.draft, site_ids: [...retired, 'tax', 'gsxt']};
  if (source === 'server') state.workspace.draft = draft;
  else await page.addInitScript(({ownerId, projectId, draft, revision}) => {
    localStorage.setItem(`bb-integrity-recovery:${ownerId}:${projectId}`, JSON.stringify({version: 'integrity-recovery-cache-v1', owner: ownerId, project: projectId, value: {revision, draft}}));
  }, {ownerId, projectId, draft, revision: state.workspace.revision});
  await install(page, state); await page.goto(route);
  await expect(page.locator('#integrity-site-count')).toHaveText('（已选 2 个）');
  for (const id of retired) await expect(page.locator(`[name=integrity-site][value="${id}"]`)).toHaveCount(0);
  await expect(page.locator('[name=integrity-site][value="gsxt"]')).toBeChecked();
  expect(writes(state)).toEqual([]);
  await page.locator('#integrity-save').click();
  await expect.poll(() => state.drafts.length).toBe(1);
  expect(state.drafts[0].draft.site_ids).toEqual(['tax', 'gsxt']);
  await page.reload(); await expect(page.locator('#integrity-site-count')).toHaveText('（已选 2 个）');
});

test('current all/group selections total 54, including 6 basic credit items', async ({page}) => {
  const state = fixture(); state.workspace.draft.site_ids = [];
  await install(page, state); await page.goto(route);
  await expect(page.locator('[name=integrity-site]')).toHaveCount(54);
  await page.locator('[data-site-group="基础征信"]').check();
  await expect(page.locator('[name=integrity-site]:checked')).toHaveCount(6);
  await expect(page.locator('#integrity-ext-modal-dismiss')).toBeVisible();
  await page.locator('#integrity-ext-modal-dismiss').click();
  await page.locator('#integrity-all').click();
  await expect(page.locator('#integrity-site-count')).toHaveText('（已选 54 个）');
  await expect(page.locator('[name=integrity-site][value="nfra"]')).toBeChecked();
  await page.locator('#integrity-none').click();
  await expect(page.locator('[name=integrity-site]:checked')).toHaveCount(0);
  await expect(page.locator('#integrity-start')).toBeDisabled();
  expect(writes(state)).toEqual([]);
});

test('historical selection adoption filters only new preparation and keeps old records', async ({page}) => {
  const state = fixture(), history = historicalRounds(state);
  await install(page, state); await page.goto(`${route}&run=${checkId}`);
  await expect(page.locator('[data-evidence="0:credit-china"]')).toBeAttached();
  await page.locator('#integrity-use-round').click();
  await expect(page.locator('.integrity-modal[open]')).not.toContainText('信用中国');
  await page.locator('#integrity-adopt-confirm').click();
  await expect(page.locator('[name=integrity-site]:checked')).toHaveCount(2);
  for (const id of retired) await expect(page.locator(`[name=integrity-site][value="${id}"]`)).toHaveCount(0);
  await page.reload(); await expect(page.locator('[name=integrity-site]:checked')).toHaveCount(2);
  expect(historicalRounds(state)).toEqual(history); expect(writes(state)).toEqual([]);
  // The two remaining historical items only accept companies; the roster has a person.
  await page.locator('#integrity-start').click();
  await expect(page.locator('#integrity-status')).toHaveText('人员需要选择支持人员核查的网站。');
  await expect(page.locator('#integrity-confirm')).toHaveCount(0);
  expect(writes(state)).toEqual([]);
});

test('retired-only selection becomes empty and cannot start a check', async ({page}) => {
  const state = fixture(); state.workspace.draft.site_ids = [...retired];
  await install(page, state); await page.goto(route);
  await expect(page.locator('#integrity-site-count')).toHaveText('（已选 0 个）');
  await expect(page.locator('#integrity-start')).toBeDisabled();
  expect(writes(state)).toEqual([]);
});
