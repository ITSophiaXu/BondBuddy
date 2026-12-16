import { expect,test } from '@playwright/test';
import { randomInt,randomUUID } from 'node:crypto';
import { mkdirSync,readFileSync } from 'node:fs';
import { Pool } from 'pg';

test.skip(process.env.BB_E2E_LIVE!=='1'||!process.env.BB_E2E_SMS_INBOX||!process.env.BB_E2E_PHONE_DATABASE_URL,'Requires an explicit isolated database and offline SMS inbox; sends no real SMS.');
test('username login stays SMS-free; phone binding unlocks eligibility and forgotten-password reset revokes sessions',async({page})=>{
 test.setTimeout(60_000);
 const database=process.env.BB_E2E_PHONE_DATABASE_URL!,url=new URL(database);
 expect(['127.0.0.1','localhost']).toContain(url.hostname);
 const pool=new Pool({connectionString:database});
 const username='phone_'+randomUUID().replaceAll('-','').slice(0,12),password='Synthetic-'+randomUUID().replaceAll('-','').slice(0,20),replacement='Newphone-'+randomUUID().replaceAll('-','').slice(0,20);
 const phone='139'+String(randomInt(0,100_000_000)).padStart(8,'0');
 const inbox=()=>JSON.parse(readFileSync(process.env.BB_E2E_SMS_INBOX!,'utf8')) as Record<string,{phone:string;code:string;purpose:string}>;
 const messages=()=>Object.values(inbox()).filter(m=>m.phone==='+86'+phone);
 mkdirSync('test-evidence/phone-binding',{recursive:true});
 try{
  const agreement=page.waitForResponse(r=>r.url().endsWith('/auth/agreement'));await page.goto('/#/register');expect((await (await agreement).json()).terms_version).toBe('synthetic-phone-v1');
  await page.getByLabel('用户名',{exact:true}).fill(username);await page.getByLabel('手机号',{exact:true}).fill(phone);await page.getByLabel('密码',{exact:true}).fill(password);await page.getByLabel('确认密码',{exact:true}).fill(password);await page.getByRole('checkbox').check();
  await page.getByRole('button',{name:'注册并进入工作区'}).click();await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();
  expect(messages()).toHaveLength(0);
  const owner=(await pool.query('SELECT id FROM bb_users WHERE username=$1',[username])).rows[0].id;expect(Number((await pool.query('SELECT coalesce(sum(remaining),0) n FROM bb_credit_lots WHERE owner_user_id=$1',[owner])).rows[0].n)).toBe(0);
  await page.goto('/#/account');const binding=page.locator('#phone-binding');
  await expect(binding.getByRole('heading',{name:'绑定手机号'})).toBeVisible();
  await expect(binding).toContainText('新用户赠分需验证并绑定唯一手机号后才能领取');
  for(const width of [1440,390]){
   await page.setViewportSize({width,height:1000});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
   await page.screenshot({path:'test-evidence/phone-binding/bind-'+width+'.png',fullPage:true});
  }
  await page.setViewportSize({width:1440,height:1000});
  await binding.getByLabel('验证当前登录密码').fill(password);await binding.getByLabel('手机号',{exact:true}).fill(phone);
  const sent=page.waitForResponse(r=>r.url().endsWith('/account/phone/challenges'));await binding.getByRole('button',{name:'获取验证码',exact:true}).click();
  const response=await sent;expect(response.status()).toBe(201);const message=inbox()[(await response.json()).challenge_id];expect(message.purpose).toBe('bind_phone');
  await binding.getByLabel('短信验证码',{exact:true}).fill(message.code);await binding.getByRole('button',{name:'验证并绑定手机号'}).click();
  await expect(binding).toContainText('手机号已绑定');
  const eligibility=await pool.query("SELECT count(*)::int n FROM bb_outbox o JOIN bb_users u ON u.id=o.owner_user_id WHERE u.username=$1 AND o.event_type='user.registered'",[username]);expect(eligibility.rows[0].n).toBe(1);expect(Number((await pool.query('SELECT sum(remaining) n FROM bb_credit_lots WHERE owner_user_id=$1',[owner])).rows[0].n)).toBe(50000);
  await page.getByRole('button',{name:'退出',exact:true}).click();
  await page.getByLabel('用户名',{exact:true}).fill(username);await page.getByLabel('密码',{exact:true}).fill(password);await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();expect(messages()).toHaveLength(1);
  await page.getByRole('button',{name:'退出',exact:true}).click();
  await expect(page.getByRole('heading',{name:'登录工作区',exact:true})).toBeVisible();
  await pool.query("UPDATE bb_phone_verification_challenges SET issued_at=now()-interval '61 seconds' WHERE phone_e164=$1",['+86'+phone]);
  await page.getByRole('link',{name:'忘记密码？查看找回方式',exact:true}).click();await expect(page.getByRole('heading',{name:'用绑定手机号重置密码'})).toBeVisible();
  await page.getByLabel('账号用户名',{exact:true}).fill(username);await page.getByLabel('手机号',{exact:true}).fill(phone);
  const resetCode=page.waitForResponse(r=>r.url().endsWith('/auth/phone/recovery/challenges'));await page.getByRole('button',{name:'获取验证码',exact:true}).click();
  const resetResponse=await resetCode;expect(resetResponse.status()).toBe(201);const resetMessage=inbox()[(await resetResponse.json()).challenge_id];expect(resetMessage.purpose).toBe('password_reset');
  await page.getByLabel('新密码',{exact:true}).fill(replacement);await page.getByLabel('确认新密码',{exact:true}).fill(replacement);
  await page.getByLabel('短信验证码',{exact:true}).fill(resetMessage.code==='000000'?'111111':'000000');
  await page.getByRole('button',{name:'重置密码',exact:true}).click();await expect(page.locator('[data-phone-message]')).toContainText('验证码错误');
  await expect(page.getByLabel('手机号',{exact:true})).toHaveValue(phone);
  await page.getByLabel('短信验证码',{exact:true}).fill(resetMessage.code);
  await page.screenshot({path:'test-evidence/phone-binding/password-reset-1440.png',fullPage:true});
  const reset=page.waitForResponse(r=>r.url().endsWith('/auth/phone/recovery/reset'));await page.getByRole('button',{name:'重置密码',exact:true}).click();
  const resetResult=await reset;expect(resetResult.status()).toBe(200);expect((await resetResult.json()).session_status).toBeUndefined();
  await expect(page.getByRole('heading',{name:'密码已重置',exact:true})).toBeVisible();
  await page.getByRole('link',{name:'返回登录',exact:true}).click();await page.getByLabel('用户名',{exact:true}).fill(username);await page.getByLabel('密码',{exact:true}).fill(replacement);await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();expect(messages()).toHaveLength(2);
 }finally{await pool.end();}
});
