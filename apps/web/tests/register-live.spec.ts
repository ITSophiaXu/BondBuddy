import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { login } from './live-helpers';

test.skip(process.env.BB_E2E_LIVE !== '1', 'Requires a dedicated migrated API/database; no production or mocked API is used.');

test('real UI register -> lands logged in -> logout -> login again', async ({ page }) => {
  const user = { username: `Reg_${randomUUID().replaceAll('-', '').slice(0, 16)}`, password: `Synthetic1-${randomUUID().slice(0, 16)}` };
  await page.goto('/');
  await page.locator('#to-register').click();
  await expect(page.locator('#reg-agree')).toBeVisible();
  await page.getByLabel('用户名', { exact: true }).fill(user.username);
  await page.getByLabel('密码', { exact: true }).fill(user.password);
  await page.getByLabel('确认密码', { exact: true }).fill(user.password);
  await page.getByRole('checkbox').check();
  const registered = page.waitForResponse(response => response.url().endsWith('/api/v1/auth/register'));
  await page.getByRole('button', { name: '免费注册，领取5万积分' }).click();
  const response = await registered;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON().accepted_terms_version).toBe(process.env.BB_E2E_TERMS_VERSION ?? 'synthetic-web-test-v1');
  await expect(page.getByRole('heading', { name: '任务进度与结果', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '退出' }).click();
  await expect(page.getByRole('heading', { name: '登录工作区' })).toBeVisible();
  await login(page, { username: user.username.toLowerCase(), password: user.password });
  // The same username in another case is the same, already-taken account.
  await page.getByRole('button', { name: '退出' }).click();
  await page.locator('#to-register').click();
  await expect(page.locator('#reg-agree')).toBeVisible();
  await page.getByLabel('用户名', { exact: true }).fill(user.username.toUpperCase());
  await page.getByLabel('密码', { exact: true }).fill(user.password);
  await page.getByLabel('确认密码', { exact: true }).fill(user.password);
  await page.getByRole('checkbox').check();
  await page.getByRole('button', { name: '免费注册，领取5万积分' }).click();
  await expect(page.locator('#login-message')).toHaveText('该用户名已被使用，请换一个用户名。');
});
