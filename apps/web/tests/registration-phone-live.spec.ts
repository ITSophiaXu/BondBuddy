import {expect,test} from '@playwright/test';
import {randomUUID} from 'node:crypto';
import {mkdirSync} from 'node:fs';
import {Pool} from 'pg';
test.skip(process.env.BB_E2E_LIVE!=='1'||!process.env.BB_E2E_PHONE_DATABASE_URL,'Requires an explicit isolated database; no real SMS is sent.');
test('phone is required in registration; pending contact never exposes unavailable SMS actions',async({page})=>{
 test.setTimeout(60_000);const database=process.env.BB_E2E_PHONE_DATABASE_URL!;expect(['localhost','127.0.0.1']).toContain(new URL(database).hostname);
 const pool=new Pool({connectionString:database}),username='stage1_'+randomUUID().replaceAll('-','').slice(0,12),phone='13800000816',password='Synthetic123';let posts=0;
 page.on('request',r=>{if(r.method()==='POST'&&r.url().endsWith('/auth/register'))posts++;});mkdirSync('test-evidence/registration-phone',{recursive:true});
 try{
  await page.goto('/#/register');await expect(page.getByLabel('手机号',{exact:true})).toBeVisible();await expect(page.getByText('短信验证暂未开放',{exact:false})).toBeVisible();await expect(page.getByRole('button',{name:'获取验证码'})).toHaveCount(0);
  await page.getByLabel('用户名',{exact:true}).fill(username);await page.getByLabel('密码',{exact:true}).fill(password);await page.getByLabel('确认密码',{exact:true}).fill(password);await page.getByRole('checkbox').check();
  await page.getByRole('button',{name:'注册并进入工作区',exact:true}).click();await expect(page.locator('#login-message')).toContainText('手机号');expect(posts).toBe(0);
  await page.getByLabel('手机号',{exact:true}).fill('12800000001');await page.getByRole('button',{name:'注册并进入工作区',exact:true}).click();await expect(page.locator('#login-message')).toContainText('手机号');expect(posts).toBe(0);
  await page.getByLabel('手机号',{exact:true}).fill(phone);
  for(const width of [1440,390]){await page.setViewportSize({width,height:1000});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:'test-evidence/registration-phone/register-'+width+'.png',fullPage:true});}
  const registration=page.waitForResponse(r=>r.url().endsWith('/auth/register'));await page.getByRole('button',{name:'注册并进入工作区',exact:true}).click();expect((await registration).status()).toBe(201);
  await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();
  const row=(await pool.query('SELECT id,registration_phone_e164,phone_e164,phone_verified_at FROM bb_users WHERE username=$1',[username])).rows[0];expect(row.registration_phone_e164).toBe('+86'+phone);expect(row.phone_e164).toBeNull();expect(row.phone_verified_at).toBeNull();
  expect(Number((await pool.query('SELECT coalesce(sum(remaining),0) n FROM bb_credit_lots WHERE owner_user_id=$1',[row.id])).rows[0].n)).toBe(0);
  await page.goto('/account.html#/account');await expect(page.locator('#account-info')).toContainText('+86138****0816（待验证）');await expect(page.locator('#phone-binding')).toContainText('短信验证暂未开放');await expect(page.getByRole('button',{name:'获取验证码'})).toHaveCount(0);
  await page.screenshot({path:'test-evidence/registration-phone/account-pending.png',fullPage:true});
  expect((await pool.query('SELECT count(*)::int n FROM bb_phone_verification_challenges')).rows[0].n).toBe(0);
 }finally{await pool.end();}
});
