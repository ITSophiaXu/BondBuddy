import {test,expect} from '@playwright/test';
import {mkdir} from 'node:fs/promises';import {join} from 'node:path';
import {PROJECT_QA_LIST_PRICE} from '@bondbuddy/contracts';
import {qaUploadFixture,installQaUpload11th,qaUploadUrl,qaUploadFile} from './qa-upload-11th-fixtures';
function initial(){const s=qaUploadFixture();s.convertLegacyDoc=true;s.lostPut=false;s.completeUnavailable=false;s.qa.workspace.draft={preparation_id:null,questions:[],materials:[],requirements:'',use_knowledge:false};s.qa.workspace.runs=[];s.qa.workspace.revision=0;s.qa.workspace.price=PROJECT_QA_LIST_PRICE;return s;}
for(const width of [1440,390])test('DOC source and supplement adopt canonical pins, reload, and retain provenance '+width,async({page})=>{
 const s=initial();await installQaUpload11th(page,s);await page.setViewportSize({width,height:1000});await page.goto(qaUploadUrl);
 await page.locator('#qa-upload').setInputFiles(qaUploadFile('合成问题清单.doc'));await expect.poll(()=>s.qa.drafts.length).toBe(1);await expect(page.locator('#qa-supplement')).toBeEnabled();
 const source=s.qa.workspace.draft.source!;expect(source.pin.sha256).not.toBe([...s.uploads.values()][0].declaration.sha256);await expect(page.getByRole('region',{name:'问题清单上传',exact:true})).toContainText('合成问题清单.docx');
 await page.locator('#qa-supplement').setInputFiles(qaUploadFile('合成补料.DOC'));await expect.poll(()=>s.qa.drafts.length).toBe(2);await page.reload();await expect(page.locator('#qa-supplement')).toBeEnabled();await page.locator('[data-qa-reference-panel]>summary').click();
 const row=page.locator('[data-qa-reference-row]').filter({hasText:'合成补料.docx'});await expect(row.getByRole('link',{name:'下载 DOC 原件'})).toBeVisible();await expect(row.getByRole('link',{name:'下载转换稿'})).toBeVisible();await expect(page.getByRole('region',{name:'问题清单上传',exact:true}).getByRole('link',{name:'下载 DOC 原件'})).toBeVisible();
 expect(s.uploads.size).toBe(2);expect(s.qa.workspace.draft.source).toEqual(source);expect(s.qa.answers).toEqual([]);expect(s.qa.prepares).toEqual([]);expect(s.qa.unexpected).toEqual([]);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 if(process.env.BB_QA_DOC_EVIDENCE){await mkdir(process.env.BB_QA_DOC_EVIDENCE,{recursive:true});await page.screenshot({path:join(process.env.BB_QA_DOC_EVIDENCE,'qa-converted-'+width+'.png'),fullPage:true});}
});
test('DOC conversion survives reload without uploading bytes twice or adopting raw DOC',async({page})=>{
 const s=initial();s.lostPut=true;s.conversionPending=true;await installQaUpload11th(page,s);await page.goto(qaUploadUrl);await page.locator('#qa-upload').setInputFiles(qaUploadFile('恢复原问题.doc'));
 await expect.poll(()=>s.calls.filter(c=>c.path.endsWith('/complete')).length).toBeGreaterThan(0);await expect(page.locator('[data-qa-upload-id]')).toContainText(/确认|转换/);expect(s.qa.drafts).toEqual([]);expect(s.qa.workspace.draft.source).toBeUndefined();await page.reload();
 await expect(page.locator('[data-qa-upload-action="resume"]')).toBeVisible();expect(s.uploads.size).toBe(1);s.conversionPending=false;await page.locator('[data-qa-upload-action="resume"]').click();await expect.poll(()=>s.qa.drafts.length).toBe(1);
 expect(s.calls.filter(c=>c.method==='PUT')).toHaveLength(1);expect(s.uploads.size).toBe(1);expect(s.qa.workspace.draft.source).toBeDefined();expect(s.qa.answers).toEqual([]);
});
test('failed DOC does not alter source, guides Save As and allows DOCX replacement after cancellation',async({page})=>{
 const s=initial();s.conversionFailed=true;await installQaUpload11th(page,s);await page.goto(qaUploadUrl);await page.locator('#qa-upload').setInputFiles(qaUploadFile('损坏.doc'));
 await expect(page.locator('[data-qa-upload-id]')).toContainText('另存为 .docx');expect(s.qa.drafts).toEqual([]);expect(s.qa.workspace.draft.source).toBeUndefined();await page.getByRole('button',{name:'取消本次上传',exact:true}).click();
 s.conversionFailed=false;await page.locator('#qa-upload').setInputFiles(qaUploadFile('手动另存.docx'));await expect.poll(()=>s.qa.drafts.length).toBe(1);expect(s.qa.answers).toEqual([]);expect(s.qa.prepares).toEqual([]);
});
