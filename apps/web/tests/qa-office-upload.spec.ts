import {expect,test} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';
import {qaUploadFixture,installQaUpload11th,qaUploadUrl,qaUploadFile,qaTransportWrites} from './qa-upload-11th-fixtures';
import {QaRecoveryCache} from '../src/qa-recovery-cache';
import {QaUploadJournal,qaUploadEnvelope,qaUploadContext} from '../src/qa-upload-recovery';
import {UploadRecovery} from '../src/upload-recovery';
import {ownerId,projectId} from './project-qa-continuation-fixtures';

async function drop(page:any,selector:string,name:string){const transfer=await page.evaluateHandle(({name}:{name:string})=>{const d=new DataTransfer();d.items.add(new File(['synthetic old Office bytes'],name));return d;},{name});await page.locator(selector).evaluate((input:HTMLInputElement,data:DataTransfer)=>{input.closest('[data-upload-picker]')!.dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:data}));},transfer);await transfer.dispose();}
for(const width of [1440,390])test(`QA Office rejection, drag/drop and valid replacement at ${width}`,async({page})=>{
 const s=qaUploadFixture();s.lostPut=false;s.completeUnavailable=false;await installQaUpload11th(page,s);await page.setViewportSize({width,height:960});await page.goto(qaUploadUrl);
 await expect(page.locator('#qa-upload')).toHaveAttribute('accept','.doc,.docx');await expect(page.locator('#qa-source-formats')).toHaveCount(1);
 await expect(page.locator('#qa-supplement')).toHaveAttribute('accept','.doc,.docx,.pdf,.xlsx');await expect(page.locator('#qa-supplement-formats')).toHaveCount(1);
 const original=structuredClone(s.qa.workspace.draft);
 for(const selector of ['#qa-upload','#qa-prospectus-upload','#qa-supplement'])for(const name of ['old.xls','OLD.XLS']){
  await page.locator(selector).setInputFiles(qaUploadFile(name));
  await expect(page.locator('.qa-page')).toContainText('暂不支持旧版');await expect(page.locator('.qa-page')).toContainText(name.toLowerCase().endsWith('.doc')?'保存为 .docx':'保存为 .xlsx');
  await expect(page.locator('.qa-page')).toContainText('请勿仅修改文件名后缀');await expect(page.locator('[data-qa-upload-id]')).toHaveCount(0);
  expect(qaTransportWrites(s)).toEqual([]);await expect(page.locator(selector)).toBeEnabled();
 }
 await page.locator('#qa-supplement').setInputFiles([qaUploadFile('valid.docx'),qaUploadFile('mixed-invalid.xls')]);
 await expect(page.getByRole('alert').filter({hasText:'mixed-invalid.xls'})).toBeVisible();expect(qaTransportWrites(s)).toEqual([]);
 await page.locator('#qa-upload').setInputFiles(qaUploadFile('source.xls'));await expect(page.getByRole('region',{name:'问题清单上传',exact:true})).toContainText('再从“补充项目材料”上传');
 await drop(page,'#qa-upload','source-only.XLS');await expect(page.locator('.qa-page')).toContainText('source-only.XLS');expect(qaTransportWrites(s)).toEqual([]);
 await drop(page,'#qa-supplement','drag.XLS');await expect(page.getByRole('alert').filter({hasText:'drag.XLS'})).toBeVisible();expect(qaTransportWrites(s)).toEqual([]);
 expect(s.qa.workspace.draft).toEqual(original);expect(s.qa.answers).toEqual([]);
 const dir=process.env.BB_QA_OFFICE_EVIDENCE_DIR;if(dir){await mkdir(dir,{recursive:true});await page.screenshot({path:join(dir,`qa-xls-${width}.png`),fullPage:true});}
 // The invalid selection created no recovery item: a valid replacement works immediately.
 await page.locator('#qa-supplement').setInputFiles(qaUploadFile('converted.xlsx'));await expect.poll(()=>s.uploads.size).toBe(1);await expect(page.locator('[data-qa-upload-id]')).toHaveCount(0);
 await expect(page.locator('.qa-reference-panel')).toContainText('converted.xlsx');expect(s.qa.answers).toEqual([]);expect(s.qa.unexpected).toEqual([]);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});

test('old pending DOC journal is resumable and remains cancellable without automatic upload',async({page})=>{
 const s=qaUploadFixture();await installQaUpload11th(page,s);await page.goto(qaUploadUrl);
 const storage=new Map<string,string>(),store={get length(){return storage.size;},key:(i:number)=>[...storage.keys()][i]??null,getItem:(k:string)=>storage.get(k)??null,setItem:(k:string,v:string)=>{storage.set(k,v)},removeItem:(k:string)=>{storage.delete(k)}};
 const base={revision:s.qa.workspace.revision,draft:structuredClone(s.qa.workspace.draft),needsKnowledgeChoice:false};
 const declaration={filename:'old-pending.doc',media_type:'application/msword',role:'other',sha256:'a'.repeat(64),byte_size:32} as const;
 const e=qaUploadEnvelope(ownerId,projectId,'supplement',base,[declaration]);new QaUploadJournal(ownerId,projectId,store).save(e,null);
 const core=new UploadRecovery({} as any,ownerId,projectId,'qa-supplement',()=>true,{store});core.begin(declaration,qaUploadContext(e,0),e.items[0].id);
 await page.evaluate(values=>{for(const[k,v]of values)localStorage.setItem(k,v);},[...storage]);await page.reload();
 await expect(page.locator('[data-qa-upload-id]')).toContainText('old-pending.doc');await expect(page.locator('[data-qa-upload-id]')).not.toContainText('另存为');
 await expect(page.locator('[data-qa-upload-action="resume"]')).toHaveCount(1);expect(qaTransportWrites(s)).toEqual([]);
 await page.getByRole('button',{name:'取消本次上传',exact:true}).click();await expect(page.locator('[data-qa-upload-id]')).toHaveCount(0);await expect(page.locator('#qa-supplement')).toBeEnabled();expect(qaTransportWrites(s)).toEqual([]);
});
