import { expect, test } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { emptyNafmiiUpdate, reportingWindow } from '@bondbuddy/contracts';
import { fixture, install, projectId, sourceDeclaration, assertFixture, expectNoExecution } from './authoring-source-guide-fixtures';

test.afterEach(async ({page}) => { await assertFixture(page); });
function associationFixture() {
  const s=fixture();s.project.market='nafmii';s.project.offering='mtn';
  s.project.update_details!.reporting_cutoff='2026-09-30';
  s.project.update_details!.target_reporting_periods=reportingWindow('nafmii','mtn','2026-09-30');
  s.project.update_details!.source_prospectuses=s.materials.filter(m=>['historical','reference'].includes(m.role)).map(m=>sourceDeclaration(m,{market:'nafmii',offering:'mtn',update_confirmation:{same_offering:true,target_issuer_name:s.project.issuer_name!,target_market:'nafmii',target_offering:'mtn'}}));
  return s;
}
test('manual stage and scope persist, switch modes locally, and never start parsing or execution', async ({page})=>{
  const s=associationFixture();await install(page,s);await page.goto(`/#/projects/${projectId}`);
  await page.getByRole('button',{name:'编辑项目信息',exact:true}).click();
  await expect(page.locator('[data-nafmii-update]')).toBeVisible();
  for(const stage of ['application','feedback','sealing']) {
    await page.getByLabel('本次注册项目阶段',{exact:true}).selectOption(stage);
    await expect(page.locator('[data-nafmii-result]')).toContainText('全文更新');
    await expect(page.getByLabel('本次财务更新内容',{exact:true})).toBeHidden();
  }
  await page.getByLabel('本次注册项目阶段',{exact:true}).selectOption('approved_unissued');
  await expect(page.locator('[data-nafmii-baseline]')).toContainText('封卷稿');
  await page.getByLabel('本次财务更新内容',{exact:true}).selectOption('annual');
  await expect(page.locator('[data-nafmii-result]')).toContainText('全文更新');
  await page.getByLabel('本次注册项目阶段',{exact:true}).selectOption('approved_issued');
  await expect(page.locator('[data-nafmii-baseline]')).toContainText('最新发行一期');
  await page.getByLabel('本次财务更新内容',{exact:true}).selectOption('interim');
  await page.locator('[name="nafmii_latest_baseline"]').check();
  await expect(page.locator('[data-nafmii-result]')).toContainText('第八章简易更新');
  await page.getByRole('button',{name:'保存修改',exact:true}).click();
  await expect.poll(()=>s.project.update_details!.nafmii_update?.latest_baseline_confirmed).toBe(true);
  await page.reload();await expect(page.locator('#draft-form')).toBeVisible();
  await expect(page.getByLabel('本次注册项目阶段',{exact:true})).toHaveValue('approved_issued');
  await expect(page.getByLabel('本次财务更新内容',{exact:true})).toHaveValue('interim');
  await expect(page.locator('[name="nafmii_latest_baseline"]')).toBeChecked();
  await expect(page.locator('[data-nafmii-result]')).toContainText('第八章简易更新');
  if(process.env.BB_NAFMII_EVIDENCE){
    await mkdir(process.env.BB_NAFMII_EVIDENCE,{recursive:true});
    for(const [name,width,height] of [['desktop',1440,1000],['mobile',390,844]] as const){
      await page.setViewportSize({width,height});await page.locator('[data-nafmii-update]').scrollIntoViewIfNeeded();
      await page.screenshot({path:join(process.env.BB_NAFMII_EVIDENCE,`implementation-${name}.png`)});
      expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
    }
  }
  await page.getByLabel('最新报告期年份',{exact:true}).selectOption('2026');
  await page.locator('[name="reporting_quarter"][value="12-31"]').check();
  await expect(page.locator('[data-nafmii-result]')).toContainText('年末');
  expect(s.calls.filter(c=>c.method==='POST'&&/parse|ocr|recogn|model/.test(c.path))).toEqual([]);
  expectNoExecution(s);
});
test('new association task cannot start without manual context; simple update can start after confirmation',async({page})=>{
  const s=associationFixture();await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);
  await expect(page.locator('#execute-input')).toBeDisabled();
  await expect(page.locator('#start-disabled-reason')).toContainText('项目所处阶段');
  s.project.update_details!.nafmii_update={...emptyNafmiiUpdate(),project_stage:'approved_issued',financial_update:'interim',latest_baseline_confirmed:true};
  await page.reload();await expect(page.locator('#execute-input')).toBeEnabled();
  await expect(page.locator('[data-update-mode-label]')).toHaveText('第八章简易更新');
  expectNoExecution(s);
});
test('exchange form hides association controls and preserves the existing flow',async({page})=>{
  const s=fixture();await install(page,s);await page.goto(`/#/projects/${projectId}`);
  await page.getByRole('button',{name:'编辑项目信息',exact:true}).click();
  await expect(page.locator('[data-nafmii-update]')).toBeHidden();
  await page.getByLabel('发行市场',{exact:true}).selectOption('nafmii');
  await expect(page.locator('[data-nafmii-update]')).toBeVisible();
  await page.getByLabel('发行市场',{exact:true}).selectOption('sse');
  await expect(page.locator('[data-nafmii-update]')).toBeHidden();
  expectNoExecution(s);
});

test('incremental prototype presents the same simple-update controls at desktop and mobile sizes',async({page})=>{
 await page.goto('/@fs/'+resolve('../../product-prototype/public/nafmii-update-flow.html').replaceAll('\\','/'));
 await expect(page.locator('[data-nafmii-result]')).toContainText('第八章简易更新');
 if(process.env.BB_NAFMII_EVIDENCE){
  for(const [name,width,height] of [['desktop',1440,1000],['mobile',390,844]] as const){
   await page.setViewportSize({width,height});await page.screenshot({path:join(process.env.BB_NAFMII_EVIDENCE,`prototype-${name}.png`)});
   expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
  }
 }
});
