import {expect,test} from '@playwright/test';
import {UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE} from '@bondbuddy/contracts';
import {fixture,install,projectId,sourceDeclaration,assertFixture,expectNoExecution,material,auditId} from './authoring-source-guide-fixtures';

test.afterEach(async({page})=>{await assertFixture(page);});

test('source-only and supporting notes cannot start, while audit or annual/interim reports enable starting and deletion blocks again',async({page})=>{
  const s=fixture();s.materials=s.materials.filter(m=>m.role!=='audit');
  s.project.update_details!.source_prospectuses=s.materials.map(m=>sourceDeclaration(m));
  await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);
  await expect(page.locator('#execute-input')).toBeDisabled();
  await expect(page.locator('#start-disabled-reason')).toHaveText(UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE);
  await page.locator('#execute-input').dispatchEvent('click');expectNoExecution(s);
  s.materials.push(material(auditId,1,'notes','合成财务附注.pdf'));
  await page.reload();await expect(page.locator('#execute-input')).toBeDisabled();
  for(const role of ['audit','financial','interimFinancial'] as const){
    s.materials[s.materials.length-1]=material(auditId,1,role,'合成报告.pdf');
    await page.reload();await expect(page.locator('#execute-input')).toBeEnabled();
  }
  s.materials.pop();await page.reload();
  await expect(page.locator('#execute-input')).toBeDisabled();
  await expect(page.locator('#start-disabled-reason')).toHaveText(UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE);
  expectNoExecution(s);
});
