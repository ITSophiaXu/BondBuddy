import { expect, test } from '@playwright/test';
import { assertFixture, expectNoExecution, fixture, historicalId, install, projectId, sourceDeclaration } from './authoring-source-guide-fixtures';

test('source relationship saves without a separate format choice', async ({ page }) => {
  const state = fixture();
  state.project.update_details!.source_prospectuses = state.materials
    .filter(material => ['historical', 'reference'].includes(material.role))
    .map(material => sourceDeclaration(material));
  await install(page, state);
  await page.goto(`/#/projects/${projectId}?step=materials`);
  const relationship = page.locator(`[data-source-material="${historicalId}"] [data-source-field="relation"]`);
  await expect(relationship).toBeVisible();
  await expect(page.locator('[data-format-template], .source-format-choice, .source-format-notice')).toHaveCount(0);
  await relationship.selectOption('parent');
  await expect.poll(() => state.project.update_details!.source_prospectuses?.find(source => source.material_id === historicalId)?.relation).toBe('parent');
  await expect(page.locator('#save-state')).toHaveText('已保存');
  expect(state.project.update_details!.format_template).toBeUndefined();
  expectNoExecution(state);
  await assertFixture(page);
});
