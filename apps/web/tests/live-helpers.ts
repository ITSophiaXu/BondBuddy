import { expect, type Page, type PlaywrightWorkerArgs } from '@playwright/test';
import { randomInt, randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';

// Shared by the BB_E2E_LIVE suites; they need a dedicated migrated API/database, never production.
export const origin = process.env.BB_E2E_BASE_URL ?? 'http://127.0.0.1:5173';
export async function account(playwright: PlaywrightWorkerArgs['playwright']) {
  if (!process.env.BB_E2E_SMS_INBOX) throw new Error('Live fixtures require an explicit offline BB_E2E_SMS_INBOX; real SMS is never sent by default');
  const username = '139'+String(randomInt(0,100_000_000)).padStart(8,'0');
  const password = `Synthetic-${randomUUID()}`;
  const request = await playwright.request.newContext({ baseURL: origin, ignoreHTTPSErrors: true });
  const sent = await request.post('/api/v1/auth/phone/challenges', { headers: { Origin: origin }, data: { phone: username } });
  expect(sent.status()).toBe(201);
  const challenge_id = (await sent.json()).challenge_id;
  const inbox = JSON.parse(readFileSync(process.env.BB_E2E_SMS_INBOX,'utf8'));
  const result = await request.post('/api/v1/auth/register', { headers: { Origin: origin }, data: {
    phone: username, challenge_id, code: inbox[challenge_id].code, password, accepted_terms_version: process.env.BB_E2E_TERMS_VERSION ?? 'synthetic-web-test-v1'
  } });
  expect(result.status()).toBe(201); await request.dispose();
  return { username, password };
}
export async function login(page: Page, user: { username: string; password: string }) {
  await page.goto('/');
  await page.getByLabel('手机号或用户名', { exact: true }).fill(user.username);
  await page.getByLabel('密码', { exact: true }).fill(user.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  if (await page.getByRole('button', { name:'打开菜单', exact:true }).isVisible()) await page.getByRole('button', { name:'打开菜单', exact:true }).click();
  await page.getByRole('link', { name: '任务进度与结果', exact: true }).first().click();
  await expect(page.getByRole('heading', { name: '任务进度与结果', exact: true })).toBeVisible();
}
