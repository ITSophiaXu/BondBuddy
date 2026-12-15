import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { randomInt, randomUUID } from 'node:crypto';

// Local API injects an offline transport and writes a disposable inbox outside the source tree.
// No real SMS provider, shared database or production registration is used by this test.
test.skip(process.env.BB_E2E_LIVE!=='1'||!process.env.BB_E2E_SMS_INBOX,'Requires an isolated API/database and explicit offline SMS inbox.');
test('real UI and API: phone registration, logout and phone/password login',async({page})=>{
  const phone='139'+String(randomInt(0,100_000_000)).padStart(8,'0'),password='Synthetic-'+randomUUID();
  await page.goto('/#/register');
  await expect(page.locator('#terms-version')).toHaveText(process.env.BB_E2E_TERMS_VERSION??'synthetic-phone-v1');
  await page.getByLabel('手机号',{exact:true}).fill(phone);
  const sent=page.waitForResponse(r=>r.url().endsWith('/api/v1/auth/phone/challenges'));
  await page.getByRole('button',{name:'获取验证码',exact:true}).click();
  const response=await sent;expect(response.status()).toBe(201);
  const challenge=(await response.json()).challenge_id;
  const inbox=JSON.parse(readFileSync(process.env.BB_E2E_SMS_INBOX!,'utf8')) as Record<string,{phone:string;code:string}>;
  expect(inbox[challenge].phone).toBe('+86'+phone);
  await page.getByLabel('短信验证码',{exact:true}).fill(inbox[challenge].code);
  await page.getByLabel('密码',{exact:true}).fill(password);await page.getByLabel('确认密码',{exact:true}).fill(password);
  await page.getByRole('checkbox').check();
  const registered=page.waitForResponse(r=>r.url().endsWith('/api/v1/auth/register'));
  await page.getByRole('button',{name:'注册并进入工作区'}).click();expect((await registered).status()).toBe(201);
  await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'退出',exact:true}).click();
  await page.getByLabel('手机号或用户名',{exact:true}).fill('+86'+phone);await page.getByLabel('密码',{exact:true}).fill(password);
  const logged=page.waitForResponse(r=>r.url().endsWith('/api/v1/auth/login'));
  await page.getByRole('button',{name:'登录',exact:true}).click();expect((await logged).status()).toBe(200);
  await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();
});
