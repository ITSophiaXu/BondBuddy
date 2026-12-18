import { expect, test } from '@playwright/test';
import { reportingWindow, emptyNafmiiUpdate } from '@bondbuddy/contracts';
import { join } from 'node:path';
import { mkdir } from 'node:fs/promises';
import { fixture, install, projectId, historicalId, sourceDeclaration, assertFixture, expectNoExecution, addActiveRun } from './authoring-source-guide-fixtures';
import { fixtureRequest, fixtureJson } from './billing-fixture-wire';

test.afterEach(async ({ page }) => { await assertFixture(page); });

for (const [market, offering, first] of [['sse', 'private', 'relation'], ['nafmii', 'mtn', 'same_offering']] as const) {
  test(`source market stays required while ${offering} is inferred after either answer order`, async ({ page }) => {
    const s = fixture();
    Object.assign(s.project, { market, offering });
    if (market === 'nafmii') s.project.update_details!.nafmii_update = { ...emptyNafmiiUpdate(), project_stage: 'filing', update_mode: 'full', latest_baseline_confirmed: true };
    s.project.update_details!.target_reporting_periods = reportingWindow(market, offering, '2026-06-30');
    s.project.update_details!.source_prospectuses = s.materials.filter(m => ['historical', 'reference'].includes(m.role)).map(m => sourceDeclaration(m, {
      market, offering, update_confirmation: { same_offering: true, target_issuer_name: s.project.issuer_name, target_market: market, target_offering: offering }
    }));
    const original = s.project.update_details!.source_prospectuses.find(p => p.material_id === historicalId)!;
    Object.assign(original, { relation: null, market: null, offering: null });
    delete original.update_confirmation;
    const periods = structuredClone(original.reporting_periods);
    await install(page, s);
    // Current direct-start flow locks the saved draft and requests its fixed quote.
    // This synthetic zero-balance response stops before any execution request.
    await page.route(`**/api/v1/projects/${projectId}/credit-quote`, async route => {
      const body = fixtureRequest(route.request());
      expect(body).toEqual({ input_revision: s.locked.at(-1)!.response.input_revision, input_hash: s.locked.at(-1)!.response.input_hash });
      s.quotes.push(body);
      await route.fulfill({ json: fixtureJson(route, { enabled: true, quote: { quote_id: 'synthetic-confirmed-type-quote', project_id: projectId, ...body,
        task_type: 'interim', points: 17900, price_version: 'synthetic-v1', reason: '合成一期编制', created_at: '2026-12-17T00:00:00Z' },
        balance: { available: 0, frozen: 0 }, shortage: 17900, reason: null }) });
    });
    await page.goto(`/#/projects/${projectId}?step=materials`);
    const card = page.locator(`[data-source-material="${historicalId}"]`);
    const choose = (field: string) => card.locator(`[data-source-field="${field}"][value="${field === 'relation' ? 'same_issuer' : 'true'}"]`).check();
    await expect(card.locator('[data-source-field="market"]')).toBeVisible();
    await expect(card.locator('[data-source-field="market"]')).toHaveValue('');
    await expect(card.locator('[data-source-field="offering"]')).toHaveCount(0);
    await expect(card.locator('[data-source-required-message]')).toHaveText('请选择原发行市场。');
    await choose(first);
    await expect(card.locator('[data-source-field="market"]')).toBeVisible();
    await choose(first === 'relation' ? 'same_offering' : 'relation');
    await expect(card.locator('[data-source-field="market"]')).toHaveValue('');
    await expect(page.locator('#execute-input')).toBeDisabled();
    await card.locator('[data-source-field="market"]').selectOption(market);
    await expect(card.locator('[data-source-field="market"]')).toHaveAttribute('required', '');
    const marketBounds = await card.locator('.source-market').boundingBox(), questionBounds = await card.locator('.source-scope-question').first().boundingBox();
    expect(marketBounds!.y + marketBounds!.height).toBeLessThanOrEqual(questionBounds!.y);
    await expect(card.locator('[data-source-required-message]')).toHaveText('原稿信息已填写完整。');
    await expect(page.locator('#save-state')).toHaveText('已保存');
    expect(s.project.update_details!.source_prospectuses.find(p => p.material_id === historicalId)).toMatchObject({ market, offering, reporting_periods: reportingWindow(market, offering, periods.at(-1)!.end!) });
    expectNoExecution(s);
    await page.reload();
    await expect(card.locator('[data-source-field="market"]')).toBeVisible();
    await expect(card.locator('[data-source-field="offering"]')).toHaveCount(0);
    await card.locator('[data-source-field="quarter"][value="06-30"]').check();
    await expect(page.locator('#save-state')).toHaveText('已保存');
    expect(s.project.update_details!.source_prospectuses.find(p => p.material_id === historicalId)!.reporting_periods).toEqual(reportingWindow(market, offering, '2023-06-30'));
    await card.locator('[data-source-field="same_offering"][value="false"]').check();
    await expect(card.locator('[data-source-field="market"]')).toBeVisible();
    await expect(page.locator('#execute-input')).toBeDisabled();
    await choose('same_offering');
    await expect(page.locator('#execute-input')).toBeEnabled();
    await page.locator('#execute-input').click();
    await expect.poll(() => s.quotes.length).toBe(1);
    expect(s.locked).toHaveLength(1);
    expect(s.locked[0].project.update_details!.source_prospectuses!.find(p => p.material_id === historicalId)).toMatchObject({ market, offering, relation: 'same_issuer', update_confirmation: { same_offering: true } });
    expect(s.executes).toEqual([]);
  });
}

test('only the missing offering is inferred after restoration; selected cross-market facts and periods are preserved', async ({ page }) => {
  const s = fixture();
  s.project.update_details!.source_prospectuses = s.materials.filter(m => ['historical', 'reference'].includes(m.role)).map(m => sourceDeclaration(m, { market: m.material_id === historicalId ? 'sse' : 'szse', offering: m.material_id === historicalId ? null : 'private' }));
  const periods = structuredClone(s.project.update_details!.source_prospectuses[0].reporting_periods);
  await install(page, s); await page.goto(`/#/projects/${projectId}?step=materials`);
  const card = page.locator(`[data-source-material="${historicalId}"]`);
  await expect(page.locator('#save-state')).toHaveText('已保存');
  await expect.poll(() => s.patches.length).toBe(1);
  await expect(card.locator('[data-source-field="market"]')).toBeVisible();
  expect(s.project.update_details!.source_prospectuses.map(p => [p.market, p.offering])).toEqual([['sse', 'private'], ['szse', 'private']]);
  expect(s.project.update_details!.source_prospectuses[0].reporting_periods).toEqual(periods);
  if (process.env.BB_CONFIRMED_TYPE_EVIDENCE) {
    await mkdir(process.env.BB_CONFIRMED_TYPE_EVIDENCE, { recursive: true });
    await page.addStyleTag({ content: '.authoring-actions,.authoring-actions *,.ba-dock{visibility:hidden!important}' });
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 1100 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await card.screenshot({ path: join(process.env.BB_CONFIRMED_TYPE_EVIDENCE, `confirmed-source-${width}.png`) });
    }
  }
  await page.reload(); await expect(card.locator('[data-source-field="market"]')).toBeVisible();
  expect(s.patches).toHaveLength(1); expectNoExecution(s);
});

test('stale target confirmations and active tasks never trigger draft completion', async ({ page }) => {
  for (const mode of ['stale', 'active'] as const) {
    const s = fixture();
    s.project.update_details!.source_prospectuses = s.materials.filter(m => ['historical', 'reference'].includes(m.role)).map(m => sourceDeclaration(m, { market: null, offering: null }));
    if (mode === 'stale') {
      s.project.offering = 'public';
      s.project.update_details!.target_reporting_periods = reportingWindow('sse', 'public', '2026-06-30');
    } else addActiveRun(s);
    const before = structuredClone(s.project.update_details!.source_prospectuses);
    await page.goto('about:blank'); await install(page, s); await page.goto(`/#/projects/${projectId}?step=materials`);
    await expect(page.locator('#start-disabled-reason')).toContainText(mode === 'active' ? '已有任务正在处理' : '补齐');
    expect(s.project.update_details!.source_prospectuses).toEqual(before);
    expect(s.patches).toEqual([]); expectNoExecution(s); await assertFixture(page);
  }
});
