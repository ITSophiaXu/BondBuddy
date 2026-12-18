import {expect,test} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {fixture,install,projectId,historicalId,sourceDeclaration,assertFixture,expectNoExecution,addActiveRun} from './authoring-source-guide-fixtures';

test.afterEach(async({page})=>{await assertFixture(page);});

test('only the source card changes: confirmations persist, unsupported answers block, same offering across exchanges is permitted',async({page})=>{
  const s=fixture();
  s.project.update_details!.source_prospectuses=s.materials.filter(m=>['historical','reference'].includes(m.role)).map(m=>sourceDeclaration(m));
  const original=s.project.update_details!.source_prospectuses.find(p=>p.material_id===historicalId)!;
  delete original.update_confirmation;
  await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);
  const card=page.locator(`[data-source-material="${historicalId}"]`);
  await expect(card.locator('[data-source-field="relation"]:checked')).toHaveCount(0);
  await expect(card.locator('[data-source-field="same_offering"]:checked')).toHaveCount(0);
  await expect(card.locator('select[data-source-field="relation"]')).toHaveCount(0);
  await expect(card.locator('[data-source-field="market"]')).toBeHidden();
  await expect(card.locator('[data-source-field="offering"]')).toBeHidden();
  await expect(page.locator('#execute-input')).toBeDisabled();
  await card.locator('[data-source-field="relation"][value="different_issuer"]').check();
  await expect(card.locator('[data-source-field="market"]')).toBeVisible();
  await expect(card.locator('[data-source-field="offering"]')).toBeVisible();
  await expect(card.locator('[data-source-issuer-soon]')).toBeVisible();
  await expect(page.locator('#execute-input')).toBeDisabled();
  await card.locator('[data-source-field="relation"][value="same_issuer"]').check();
  await expect(card.locator('[data-source-field="market"]')).toBeHidden();
  await card.locator('[data-source-field="same_offering"][value="false"]').check();
  await expect(card.locator('[data-source-field="market"]')).toBeVisible();
  await expect(card.locator('[data-source-offering-soon]')).toContainText('即将上线');
  await expect(page.locator('#execute-input')).toBeDisabled();
  await card.locator('[data-source-field="market"]').selectOption('szse');
  await card.locator('[data-source-field="same_offering"][value="true"]').check();
  await expect(card.locator('[data-source-field="offering"]')).toHaveValue('private');
  await expect(card.locator('[data-source-field="market"]')).toBeHidden();
  await expect(card.locator('[data-source-field="offering"]')).toBeHidden();
  await expect(page.locator('#save-state')).toHaveText('已保存');
  await expect(page.locator('#execute-input')).toBeEnabled();
  await page.reload();
  await expect(card.locator('[data-source-field="relation"][value="same_issuer"]')).toBeChecked();
  await expect(card.locator('[data-source-field="same_offering"][value="true"]')).toBeChecked();
  await expect(card.locator('[data-source-field="market"]')).toHaveValue('szse');
  await expect(page.locator('#execute-input')).toBeEnabled();
  if(process.env.BB_UPDATE_SCOPE_EVIDENCE){
    await mkdir(process.env.BB_UPDATE_SCOPE_EVIDENCE,{recursive:true});
    // Isolate this card for comparison; fixed task actions and the assistant dock are outside this change.
    await page.addStyleTag({content:'.authoring-actions,.ba-dock{visibility:hidden!important}'});
    for(const width of [1440,390]){
      await page.setViewportSize({width,height:1100});
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await card.screenshot({path:join(process.env.BB_UPDATE_SCOPE_EVIDENCE,`source-card-supported-${width}.png`)});
    }
    await page.setViewportSize({width:1440,height:1100});
  }
  await card.locator('[data-source-field="same_offering"][value="false"]').check();
  await expect(card.locator('[data-source-field="offering"]')).toBeVisible();
  await card.locator('[data-source-field="offering"]').selectOption('public');
  await card.locator('[data-source-field="same_offering"][value="true"]').check();
  await expect(page.locator('#execute-input')).toBeDisabled();
  await expect(card.locator('[data-source-offering-soon]')).toBeVisible();
  if(process.env.BB_UPDATE_SCOPE_EVIDENCE)await card.screenshot({path:join(process.env.BB_UPDATE_SCOPE_EVIDENCE,'source-card-blocked.png')});
  expectNoExecution(s);
});

test('sidebar placeholders and direct feature URLs stay on the current page without opening original workspaces',async({page})=>{
  const s=fixture();await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);
  const before=page.url();
  for(const name of ['复核募集书','文件生成']){
    await page.locator('#sidebar').getByRole('link',{name,exact:true}).click();
    const dialog=page.getByRole('dialog',{name:'即将上线'});
    await expect(dialog).toContainText(name+'功能即将上线');
    if(name==='复核募集书'&&process.env.BB_UPDATE_SCOPE_EVIDENCE)await dialog.screenshot({path:join(process.env.BB_UPDATE_SCOPE_EVIDENCE,'feature-coming-soon.png')});
    expect(page.url()).toBe(before);
    await dialog.getByRole('button',{name:'知道了'}).click();
  }
  for(const hash of ['#consistency?project='+projectId,'#review?project='+projectId,'#generate?project='+projectId,'#/projects/'+projectId+'/review']){
    await page.evaluate(hash=>{location.hash=hash;},hash);
    const dialog=page.getByRole('dialog',{name:'即将上线'});await expect(dialog).toBeVisible();
    await dialog.getByRole('button',{name:'知道了'}).click();
    await expect(page.locator('[data-source-material]').first()).toBeVisible();
  }
  expect(s.calls.filter(c=>/file-generation|consistency|\/review\//.test(c.path))).toEqual([]);
  expectNoExecution(s);
});

test('card prototype follows the same supported and unavailable answer states',async({page})=>{
  await page.goto('/@fs/'+resolve('../../product-prototype/public/source-update-scope.html').replaceAll('\\','/'));
  const card=page.locator('.source-prospectus');await expect(card).toBeVisible();
  await expect(card.locator('[data-source-field="market"]')).toBeHidden();
  await expect(card.locator('[data-source-field="offering"]')).toBeHidden();
  await card.locator('[data-source-field="same_offering"][value="false"]').check();
  await expect(card.locator('[data-source-field="market"]')).toBeVisible();
  await card.locator('[data-source-field="relation"][value="same_issuer"]').check();
  await card.locator('[data-source-field="same_offering"][value="true"]').check();
  await expect(card.locator('[data-source-required-message]')).toHaveText('原稿信息已填写完整。');
  await expect(card.locator('[data-source-field="market"]')).toBeHidden();
  await expect(card.locator('[data-source-field="offering"]')).toBeHidden();
  if(process.env.BB_UPDATE_SCOPE_EVIDENCE)for(const width of [1440,390]){
    await page.setViewportSize({width,height:1100});
    await card.screenshot({path:join(process.env.BB_UPDATE_SCOPE_EVIDENCE,`prototype-supported-${width}.png`)});
  }
});

test('type dropdowns expand only for an explicit different answer and retain that rule after reload',async({page})=>{
  const s=fixture();
  s.project.update_details!.source_prospectuses=s.materials.filter(m=>['historical','reference'].includes(m.role)).map(m=>sourceDeclaration(m));
  const original=s.project.update_details!.source_prospectuses.find(p=>p.material_id===historicalId)!;delete original.update_confirmation;
  await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);
  const card=page.locator(`[data-source-material="${historicalId}"]`),market=card.locator('[data-source-field="market"]');
  await expect(market).toBeHidden();
  await expect(market).not.toHaveAttribute('required','');
  await card.locator('[data-source-field="same_offering"][value="false"]').check();await expect(market).toBeVisible();
  await market.selectOption('nafmii');await expect(market).toBeVisible();
  await card.locator('[data-source-field="offering"]').selectOption('mtn');
  await expect(card.locator('[data-source-field="same_offering"][value="false"]')).toBeChecked();
  await expect(card.locator('[data-source-field="offering"]')).toBeVisible();
  await card.locator('[data-source-field="relation"][value="different_issuer"]').check();
  await card.locator('[data-source-field="same_offering"][value="true"]').check();await expect(market).toBeVisible();
  await expect(market).toHaveAttribute('required','');
  await expect(page.locator('#save-state')).toHaveText('已保存');
  await page.reload();await expect(market).toBeVisible();
  await card.locator('[data-source-field="relation"][value="same_issuer"]').check();await expect(market).toBeHidden();
  await expect(page.locator('#save-state')).toHaveText('已保存');
  await page.reload();await expect(market).toBeHidden();expectNoExecution(s);
});

test('active update retains stop and status without a pause control',async({page})=>{
  const s=fixture();addActiveRun(s);await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);
  await expect(page.locator('#cancel-run')).toBeVisible();
  await expect(page.locator('#pause-run')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'暂停任务',exact:true})).toHaveCount(0);
  expectNoExecution(s);
});
