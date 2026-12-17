import {INTEGRITY_PRICE} from '@bondbuddy/contracts';
import {test,expect} from '@playwright/test';
import {execFileSync} from 'node:child_process';
import {mkdir,writeFile} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {fixture,install,projectId,writes} from './integrity-continuation-fixtures';

// Synthetic browser requests only; no worker, real credit reservation or model.
const baseline='f9f74a1931cb32bf66d7d966de16b0f149ed7160';
for(const width of [1440,390])test(`direct integrity start hides held points throughout recovery at ${width}px`,async({page})=>{
  const state=fixture();state.workspace.rounds=[];state.dropCheck='after';await install(page,state);
  await page.setViewportSize({width,height:960});const path=`/#integrity?project=${projectId}`;
  const directory=process.env.BB_DIRECT_START_EVIDENCE_DIR;
  if(directory){
    const root=resolve('../..'),reference=join(root,'work/integrity-workspace.ts');
    const source=execFileSync('git',['show',baseline+':apps/web/src/integrity-workspace.ts'],{cwd:root,encoding:'utf8'}).replaceAll("from './","from '../apps/web/src/").replaceAll("import './","import '../apps/web/src/");
    await mkdir(join(root,'work'),{recursive:true});await writeFile(reference,source);await mkdir(directory,{recursive:true});
    const pattern='**/src/integrity-workspace.ts*';
    await page.route(pattern,async route=>{const response=await page.request.get('/@fs/'+reference.replaceAll('\\','/'));await route.fulfill({response});});
    await page.goto(path);await expect(page.locator('.pf-footer')).toContainText('5,000');
    await page.locator('#integrity-start').click();await expect(page.locator('#integrity-confirm')).toBeVisible();
    await page.screenshot({path:join(directory,`integrity-start-before-${width}.png`),fullPage:true});
    await page.unroute(pattern);await page.reload();
  }else await page.goto(path);
  await expect(page.locator('#integrity-start')).toBeEnabled();await expect(page.locator('.pf-footer')).not.toContainText(/积分|5,000|预留/);
  expect(state.checks).toEqual([]);await expect(page.locator('dialog[open]')).toHaveCount(0);
  if(directory)await page.screenshot({path:join(directory,`integrity-start-after-${width}.png`),fullPage:true});
  await page.locator('#integrity-start').click();await expect.poll(()=>state.accepted.size).toBe(1);
  await expect(page.locator('#integrity-retry-pending')).toBeEnabled();await expect(page.locator('#integrity-recovery')).not.toContainText(/积分|5,000|预留/);
  const original=structuredClone(state.checks[0]);expect(original.expected_points).toBe(INTEGRITY_PRICE.points);
  await page.reload();await expect(page.locator('#integrity-retry-pending')).toBeEnabled();expect(state.checks).toHaveLength(1);
  await page.locator('#integrity-retry-pending').click();await expect.poll(()=>state.checks.length).toBe(2);expect(state.checks[1]).toEqual(original);expect(state.accepted.size).toBe(1);
  const run=[...state.accepted.values()][0].round;expect(run.reserved_points).toBe(INTEGRITY_PRICE.points);await expect(page).toHaveURL(new RegExp('run='+run.run_id));
  await expect(page.locator('#integrity-records')).toBeVisible();await expect(page.locator('main')).not.toContainText(/预留|5,000|22,738/);
  if(directory)await page.screenshot({path:join(directory,`integrity-running-after-${width}.png`),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  expect(writes(state).filter(call=>call.path.endsWith('/integrity/runs'))).toHaveLength(2);expect(state.errors).toEqual([]);expect(state.unexpected).toEqual([]);
});
