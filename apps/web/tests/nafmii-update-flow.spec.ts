import {expect,test} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {emptyNafmiiUpdate,reportingWindow} from '@bondbuddy/contracts';
import {fixture,install,projectId,sourceDeclaration,assertFixture,expectNoExecution,material} from './authoring-source-guide-fixtures';
test.afterEach(async({page})=>{await assertFixture(page);});
function associationFixture(){const s=fixture();s.project.market='nafmii';s.project.offering='mtn';s.project.update_details!.reporting_cutoff='2026-09-30';s.project.update_details!.target_reporting_periods=reportingWindow('nafmii','mtn','2026-09-30');s.project.update_details!.source_prospectuses=s.materials.filter(m=>['historical','reference'].includes(m.role)).map(m=>sourceDeclaration(m,{market:'nafmii',offering:'mtn',update_confirmation:{same_offering:true,target_issuer_name:s.project.issuer_name!,target_market:'nafmii',target_offering:'mtn'}}));return s;}
test('four stages and annotated manual update modes save and restore without parsing',async({page})=>{
 const s=associationFixture();await install(page,s);await page.goto(`/#/projects/${projectId}?step=details`);
 await expect(page.getByLabel('本次注册项目阶段',{exact:true}).locator('option')).toHaveText(['请选择','申报稿','反馈稿','封卷稿','发行备案稿']);
 await expect(page.locator('#nafmii-mode-help')).toContainText('保留原章节的历史财务口径');
 await expect(page.locator('#nafmii-mode-help')).toContainText('第八章集中补充');
 await expect(page.locator('#nafmii-mode-help')).toContainText('需要更新年度审计数据时，应选择全文更新');
 for(const stage of ['application','feedback','sealing']){await page.getByLabel('本次注册项目阶段',{exact:true}).selectOption(stage);await page.getByLabel('更新方式',{exact:true}).selectOption('full');await expect(page.locator('[data-nafmii-result]')).toContainText('全文更新');}
 await page.getByLabel('更新方式',{exact:true}).selectOption('chapter_eight');await expect(page.locator('[data-nafmii-result]')).toContainText('发行备案稿');
 await page.getByLabel('本次注册项目阶段',{exact:true}).selectOption('filing');await expect(page.locator('[data-nafmii-baseline]')).toContainText('最新发行一期');await expect(page.locator('[data-nafmii-baseline]')).toContainText('最近一年审计报告对应的最新更新稿');
 await page.getByLabel('确认最新基准稿及年度审计数据',{exact:true}).check();await expect(page.locator('[data-nafmii-result]')).toContainText('第八章简易更新');
 await page.getByRole('button',{name:'保存修改',exact:true}).click();await expect.poll(()=>s.project.update_details!.nafmii_update?.version).toBe('nafmii-update-v2');
 await page.reload();await expect(page.getByLabel('更新方式',{exact:true})).toHaveValue('chapter_eight');await expect(page.getByLabel('确认最新基准稿及年度审计数据',{exact:true})).toBeChecked();
 if(process.env.BB_NAFMII_EVIDENCE){await mkdir(process.env.BB_NAFMII_EVIDENCE,{recursive:true});for(const [name,width,height]of[['desktop',1440,1000],['mobile',390,844]] as const){await page.setViewportSize({width,height});await page.locator('#nafmii-update-mode').scrollIntoViewIfNeeded();await page.screenshot({path:join(process.env.BB_NAFMII_EVIDENCE,`implementation-${name}.png`)});expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);}}
 await page.locator('[name="reporting_quarter"][value="12-31"]').check();await expect(page.locator('[data-nafmii-result]')).toContainText('年末');
 expect(s.calls.filter(c=>c.method==='POST'&&/parse|ocr|recogn|model/.test(c.path))).toEqual([]);expectNoExecution(s);
});
test('scheme, five intermediary roles and external triggers persist as manual input',async({page})=>{
 const s=associationFixture();await install(page,s);await page.goto(`/#/projects/${projectId}?step=details`);
 await page.getByText('发行方案补充',{exact:true}).click();await page.getByLabel('是否创新品种',{exact:true}).selectOption('true');await page.getByLabel('创新品种名称或安排',{exact:true}).fill('科创用途合成方案');
 await page.getByLabel('是否有担保',{exact:true}).selectOption('true');await page.getByLabel('担保人名称',{exact:true}).fill('合成担保人有限公司');await expect(page.locator('[data-nafmii-guarantor-audit]')).toContainText('本报告期审计报告');
 await page.getByLabel('是否分期发行',{exact:true}).selectOption('true');await page.getByLabel('分期发行安排',{exact:true}).fill('合成分两期发行');
 await page.getByText('中介机构与分工',{exact:true}).click();for(const name of ['牵头主承销商','联席主承销商','簿记管理人','存续期管理人','律师事务所'])await page.getByLabel(name,{exact:true}).fill('合成'+name);
 await page.getByText('外部核实事项',{exact:true}).click();await page.getByLabel('董监高变动公告',{exact:true}).check();
 await page.getByRole('button',{name:'保存修改',exact:true}).click();await expect.poll(()=>s.project.update_details!.nafmii_update?.version==='nafmii-update-v2'?s.project.update_details!.nafmii_update.plan.has_guarantee:null).toBe(true);
 await page.reload();await page.getByText('发行方案补充',{exact:true}).click();await expect(page.getByLabel('担保人名称',{exact:true})).toHaveValue('合成担保人有限公司');await page.getByText('中介机构与分工',{exact:true}).click();await expect(page.getByLabel('簿记管理人',{exact:true})).toHaveValue('合成簿记管理人');
 expect(s.calls.filter(c=>c.method==='POST'&&/parse|ocr|recogn|model/.test(c.path))).toEqual([]);expectNoExecution(s);
});
test('manual mode is required and guarantor audit upload becomes available only when triggered',async({page})=>{
 const s=associationFixture();s.project.update_details!.nafmii_update={...emptyNafmiiUpdate(),project_stage:'filing',update_mode:'chapter_eight',latest_baseline_confirmed:true};await install(page,s);await page.goto(`/#/projects/${projectId}?step=materials`);await expect(page.locator('#execute-input')).toBeEnabled();await expect(page.locator('[data-update-mode-label]')).toHaveText('第八章简易更新');
 const v=s.project.update_details!.nafmii_update;v.plan.has_guarantee=true;v.plan.guarantor_name='合成担保人';await page.reload();await expect(page.getByLabel('为担保人财务、评级及资质材料选择文件',{exact:true})).toBeVisible();await expect(page.locator('#execute-input')).toBeDisabled();await expect(page.locator('#start-disabled-reason')).toContainText('本报告期审计报告');
 s.materials.push(material('guarantor-audit',1,'guarantorMaterials','合成担保人审计报告.pdf'));v.plan.guarantor_audit_confirmed=true;await page.reload();await expect(page.locator('#execute-input')).toBeEnabled();expectNoExecution(s);
});
test('exchange form hides association controls; old drafts require a new explicit choice',async({page})=>{
 const s=fixture();await install(page,s);await page.goto(`/#/projects/${projectId}?step=details`);await expect(page.locator('[data-nafmii-update]')).toBeHidden();await page.getByLabel('发行市场',{exact:true}).selectOption('nafmii');await expect(page.locator('[data-nafmii-update]')).toBeVisible();await page.getByLabel('发行市场',{exact:true}).selectOption('sse');await expect(page.locator('[data-nafmii-update]')).toBeHidden();expectNoExecution(s);
});
test('incremental prototype displays the same annotation on desktop and mobile',async({page})=>{
 await page.goto('/@fs/'+resolve('../../product-prototype/public/nafmii-update-flow.html').replaceAll('\\','/'));await expect(page.locator('[data-nafmii-result]')).toContainText('第八章简易更新');await expect(page.locator('#nafmii-mode-help')).toContainText('保留原章节');
 if(process.env.BB_NAFMII_EVIDENCE)for(const[name,width,height]of[['desktop',1440,1000],['mobile',390,844]]as const){await page.setViewportSize({width,height});await page.screenshot({path:join(process.env.BB_NAFMII_EVIDENCE,`prototype-${name}.png`)});expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);}
});
