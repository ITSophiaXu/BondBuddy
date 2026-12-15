import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test';
import { mkdirSync } from 'node:fs';

const origin=process.env.BB_E2E_BASE_URL ?? 'http://127.0.0.1:5173',terms='synthetic-phone-v1';
type State={owner:string|null;next:number|'network'|null;registered:unknown[];phones:string[];agreement?:'unset';sms?:number};
const json=(r:Route,status:number,value:unknown)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
// UI-only fixtures; phone-registration.pg.test.ts verifies real database gates.
async function installApi(context:BrowserContext,s:State){
  await context.route('**/api/v1/**',async route=>{
    const req=route.request(),path=new URL(req.url()).pathname.replace('/api/v1','');
    if(path==='/auth/agreement')return s.agreement==='unset'?json(route,503,{code:'CAPABILITY_NOT_READY'}):json(route,200,{terms_version:terms,title:'BondBuddy 用户协议与数据保存说明',summary_url_or_path:'/#/data-policy',support_contact:null});
    if(path==='/auth/phone/challenges'){
      s.phones.push(req.postDataJSON().phone);
      if(s.sms)return json(route,s.sms,{code:s.sms===503?'CAPABILITY_NOT_READY':'RATE_LIMITED'});
      return json(route,201,{challenge_id:'synthetic-challenge',expires_at:'2026-12-15T12:05:00Z',retry_after_seconds:60});
    }
    if(path==='/auth/register'){
      s.registered.push(req.postDataJSON());const next=s.next;s.next=null;
      if(next==='network')return route.abort('failed');
      if(next)return json(route,next,{code:next===409?'IDEMPOTENCY_CONFLICT':next===429?'RATE_LIMITED':next===400?'CHALLENGE_INVALID':'AGREEMENT_REQUIRED'});
      s.owner='synthetic-phone-user';
      await context.addCookies([{name:'bb_session',value:'synthetic',url:origin,httpOnly:true},{name:'bb_csrf',value:'synthetic-csrf',url:origin}]);
      return json(route,201,{user_id:s.owner,session_status:'active',expires_at:'2026-12-15T12:15:00Z'});
    }
    if(!s.owner)return json(route,401,{code:'UNAUTHENTICATED'});
    if(path==='/me')return json(route,200,{user_id:s.owner,session_status:'active'});
    if(path==='/projects')return json(route,200,{items:[],page:{next_cursor:null,has_more:false}});
    return json(route,404,{code:'NOT_FOUND'});
  });
}
const state=():State=>({owner:null,next:null,registered:[],phones:[]});
async function fill(page:Page){
  await page.getByLabel('手机号',{exact:true}).fill('13800000001');
  await page.getByRole('button',{name:'获取验证码',exact:true}).click();
  await expect(page.locator('#login-message')).toContainText('验证码已发送');
  await page.getByLabel('短信验证码',{exact:true}).fill('123456');
  await page.getByLabel('密码',{exact:true}).fill('Synthetic-password-123');
  await page.getByLabel('确认密码',{exact:true}).fill('Synthetic-password-123');
}
const submit=(page:Page)=>page.getByRole('button',{name:'注册并进入工作区'}).click();

test('phone registration verifies code and agreement before entering workspace',async({page,context})=>{
  const s=state();await installApi(context,s);await page.goto('/');
  await expect(page.getByLabel('手机号或用户名',{exact:true})).toBeVisible();
  await page.getByRole('link',{name:'注册',exact:true}).click();
  await expect(page.locator('#terms-version')).toHaveText(terms);
  await page.getByLabel('手机号',{exact:true}).fill('12800000001');
  await page.getByRole('button',{name:'获取验证码',exact:true}).click();
  await expect(page.locator('#login-message')).toContainText('正确的中国大陆手机号');expect(s.phones).toHaveLength(0);
  await fill(page);await expect(page.locator('#send-phone-code')).toBeDisabled();
  await submit(page);await expect(page.locator('#login-message')).toContainText('勾选');expect(s.registered).toHaveLength(0);
  await page.getByRole('checkbox').check();await submit(page);
  await expect(page.getByRole('heading',{name:'任务进度与结果',exact:true})).toBeVisible();
  expect(s.registered).toEqual([{phone:'13800000001',challenge_id:'synthetic-challenge',code:'123456',password:'Synthetic-password-123',accepted_terms_version:terms}]);
});
test('changing phone discards the old challenge',async({page,context})=>{
  const s=state();await installApi(context,s);await page.goto('/#/register');await fill(page);
  await page.getByLabel('手机号',{exact:true}).fill('13800000002');
  await expect(page.getByLabel('短信验证码',{exact:true})).toHaveValue('');
  await page.getByLabel('短信验证码',{exact:true}).fill('123456');await page.getByRole('checkbox').check();await submit(page);
  await expect(page.locator('#login-message')).toContainText('先获取短信验证码');expect(s.registered).toHaveLength(0);
});
test('friendly errors preserve phone input',async({page,context})=>{
  const s=state();await installApi(context,s);await page.goto('/#/register');await fill(page);await page.getByRole('checkbox').check();
  for(const [next,text] of [[409,'该手机号已有账号'],[422,'用户协议已更新'],[429,'尝试次数过多'],[400,'验证码错误'],['network','网络连接中断']] as const){
    s.next=next;await submit(page);await expect(page.locator('#login-message')).toContainText(text);
    await expect(page.getByLabel('手机号',{exact:true})).toHaveValue('13800000001');
  }
});
test('missing agreement or SMS configuration cannot create an account',async({page,context})=>{
  const s=state();s.agreement='unset';await installApi(context,s);await page.goto('/#/register');
  await expect(page.getByRole('button',{name:'注册并进入工作区'})).toBeDisabled();
  s.agreement=undefined;s.sms=503;await page.reload();await page.getByLabel('手机号',{exact:true}).fill('13800000001');
  await page.getByRole('button',{name:'获取验证码',exact:true}).click();await expect(page.locator('#login-message')).toContainText('注册暂未开放');expect(s.registered).toHaveLength(0);
});
for(const width of [1440,390])test('phone form fits '+width+'px',async({page,context})=>{
  await page.setViewportSize({width,height:1000});await installApi(context,state());await page.goto('/#/register');
  await expect(page.locator('#terms-version')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await expect(page.getByRole('button',{name:'获取验证码',exact:true})).toBeVisible();
  mkdirSync('test-evidence/phone-registration',{recursive:true});
  await page.screenshot({path:'test-evidence/phone-registration/register-'+width+'.png',fullPage:true});
});
