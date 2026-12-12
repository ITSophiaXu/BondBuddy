import {test,expect} from '@playwright/test';
import {fixture,install,answerId,projectId,writes} from './project-qa-continuation-fixtures';
import {mkdir} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {pathToFileURL} from 'node:url';
for(const width of [1440,390])test(`shared usage bill is compact, recoverable and leaves the original QA download at ${width}px`,async({page})=>{
 const state=fixture(),run=state.workspace.runs.find(r=>r.run_id===answerId)!;
 run.usage={policy:'llm_usage_markup_v1',state:'held',charged_points:'12',refunded_points:'0',reserved_points:'2',cap_points:'8864',budget_points:'8864',unknown_requests:0,pending_requests:1,rate_version:'synthetic',multiplier_bps:'30000',updated_at:'2026-12-12T00:00:00Z',finalization_pending:true};
 await install(page,state);await page.setViewportSize({width,height:960});await page.goto(`/#qa?project=${projectId}&run=${answerId}`);
 const meter=page.getByRole('region',{name:'实际用量费用'});
 await expect(meter).toContainText('已确认消耗');await expect(meter).toContainText('12 积分');await expect(meter).toContainText('预留待确认 2 积分');await expect(meter).toContainText('封顶 8,864 积分');
 await expect(page.locator('#qa-download')).toBeEnabled();await meter.locator('summary').click();await expect(meter).toContainText('恢复重读不额外收费');await meter.locator('summary').click();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 const dir=process.env.BB_USAGE_EVIDENCE_DIR;if(dir){await mkdir(dir,{recursive:true});await page.screenshot({path:join(dir,`implementation-${width}.png`),fullPage:true});}
 run.usage={...run.usage,state:'released',refunded_points:'12',reserved_points:'0',pending_requests:0,finalization_pending:false};await page.reload();await expect(meter).toContainText('已退回 12 积分');expect(writes(state)).toEqual([]);expect(state.errors).toEqual([]);
 await page.goto(pathToFileURL(resolve('../../product-prototype/public/authoring-live-progress.html')).href+'?state=usage');await expect(page.locator('.meter')).toContainText('预留待确认 2 积分');
 if(dir)await page.screenshot({path:join(dir,`prototype-${width}.png`),fullPage:true});
});
