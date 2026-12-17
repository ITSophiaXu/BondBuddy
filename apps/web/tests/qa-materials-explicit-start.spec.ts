import {expect,test,type Page} from '@playwright/test';
import {mkdir} from 'node:fs/promises';import {join} from 'node:path';
import {PROJECT_QA_LIST_PRICE} from '@bondbuddy/contracts';
import {qaUploadFixture,installQaUpload11th,qaUploadUrl,qaUploadFile} from './qa-upload-11th-fixtures';
function initial(){const s=qaUploadFixture();s.lostPut=false;s.completeUnavailable=false;s.qa.workspace.draft={preparation_id:null,questions:[],materials:[],requirements:'',use_knowledge:false};s.qa.workspace.runs=[];s.qa.workspace.revision=0;s.qa.workspace.price=PROJECT_QA_LIST_PRICE;return s;}
async function drop(page:Page,selector:string,name:string){const data=await page.evaluateHandle(({name,bytes})=>{const d=new DataTransfer();d.items.add(new File([bytes],name));return d;},{name,bytes:qaUploadFile().buffer.toString()});await page.locator(selector).evaluate((input,data)=>input.closest('[data-upload-picker]')!.dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:data})),data);await data.dispose();}
async function evidence(page:Page,name:string){const dir=process.env.BB_QA_MATERIALS_EVIDENCE_DIR;if(dir){await mkdir(dir,{recursive:true});await page.screenshot({path:join(dir,name+'.png'),fullPage:true});}}
for(const width of [1440,390])for(const order of ['materials-first','source-first'])test(`QA explicit start and arbitrary upload order ${order} at ${width}`,async({page})=>{
 const s=initial();await installQaUpload11th(page,s);await page.setViewportSize({width,height:960});await page.goto(qaUploadUrl);
 for(const selector of ['#qa-upload','#qa-prospectus-upload','#qa-supplement']){const host=page.locator('[data-upload-picker]').filter({has:page.locator(selector)});await expect(host).toContainText('或将文件拖到这里');expect((await host.boundingBox())!.height).toBeGreaterThanOrEqual(112);}
 const preparation=page.locator('.qa-document');
 for(const id of ['qa-upload','qa-prospectus-upload','qa-supplement'])await expect(preparation.locator('#'+id)).toBeAttached();
 const orderOk=await page.evaluate(()=>{const selectors=['#qa-upload','#qa-prospectus-upload','#qa-supplement','[data-qa-reference-panel]','#qa-requirements','#qa-start'];return selectors.slice(1).every((selector,index)=>!!(document.querySelector(selectors[index])!.compareDocumentPosition(document.querySelector(selector)!)&Node.DOCUMENT_POSITION_FOLLOWING));});expect(orderOk).toBe(true);
 await expect(page.getByRole('heading',{name:'其他项目材料（选填）'})).toBeVisible();await expect(page.locator('#qa-start')).toBeDisabled();await expect(page.locator('.qa-page')).not.toContainText(/¥120|12,000|整份固定/);
 if(order==='materials-first'){
  await drop(page,'#qa-supplement','先上传的财务明细.xlsx');await expect.poll(()=>s.qa.drafts.length).toBe(1);await expect(page.locator('#qa-supplement')).toBeEnabled();
  expect(s.qa.workspace.draft.source).toBeUndefined();expect(s.qa.workspace.draft.materials).toHaveLength(1);
  await page.reload();await expect(page.locator('.qa-reference-panel')).toContainText('1 份');await expect(page.locator('#qa-start')).toBeDisabled();
  await page.locator('#qa-upload').setInputFiles(qaUploadFile('问题清单.docx'));
 }else{
  await drop(page,'#qa-upload','问题清单.docx');await expect.poll(()=>s.qa.drafts.length).toBe(1);await expect(page.locator('#qa-supplement')).toBeEnabled();
  expect(s.qa.answers).toEqual([]);await page.reload();await expect(page.locator('#qa-supplement')).toBeEnabled();
  await page.locator('#qa-supplement').setInputFiles([qaUploadFile('财务报告.docx'),qaUploadFile('业务明细.xlsx')]);
 }
 await expect.poll(()=>s.qa.drafts.length).toBe(2);await expect(page.locator('#qa-supplement')).toBeEnabled();
 const count=order==='materials-first'?1:2;expect(s.qa.workspace.draft.materials).toHaveLength(count);expect(s.qa.workspace.draft.source).toBeDefined();
 expect(s.qa.answers).toEqual([]);expect(s.qa.prepares).toEqual([]);await page.locator('#qa-select-prospectus').click();await expect(page.locator('#qa-start')).toBeEnabled();
 await page.locator('#qa-requirements').fill('请保留完整金额及单位。');await page.locator('#qa-save').click();await expect.poll(()=>s.qa.drafts.length).toBe(3);
 await page.reload();await expect(page.locator('#qa-start')).toBeEnabled();expect(s.qa.workspace.draft.materials).toHaveLength(count+1);
 await expect(page.locator('#qa-requirements')).toHaveValue('请保留完整金额及单位。');await page.locator('#qa-refresh-materials').click();await expect(page.locator('#qa-start')).toBeEnabled();expect(s.qa.answers).toEqual([]);
 await evidence(page,`qa-materials-ready-${order}-${width}`);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 await page.locator('#qa-start').click();await expect(page.locator('#qa-confirm')).toBeVisible();await expect(page.locator('.qa-modal')).not.toContainText('¥120');await expect(page.locator('.qa-modal')).not.toContainText(/积分|预留|12,000|12000/);expect(s.qa.answers).toEqual([]);
 await page.locator('#qa-confirm').click();await expect.poll(()=>s.qa.answers.length).toBe(1);expect(s.qa.prepares).toEqual([]);expect(s.qa.unexpected).toEqual([]);expect(s.qa.errors).toEqual([]);
});
test('QA initial page shows both upload zones without a prospectus and rejects legacy formats',async({page})=>{
 const s=initial();delete s.qa.workspace.prospectus;await installQaUpload11th(page,s);await page.goto(qaUploadUrl);
 await expect(page.locator('#qa-upload')).toBeEnabled();await expect(page.locator('#qa-supplement')).toBeEnabled();await expect(page.locator('#qa-start')).toBeDisabled();
 await expect(page.locator('#qa-manage-prospectus')).toHaveText('选择已保存版本');await evidence(page,'qa-materials-initial');
 await drop(page,'#qa-supplement','old.xls');await expect(page.getByRole('alert').filter({hasText:'old.xls'})).toContainText('另存为');
 await drop(page,'#qa-upload','source.xls');await expect(page.getByRole('alert').filter({hasText:'source.xls'})).toContainText('.xlsx');expect(s.uploads.size).toBe(0);
 await page.locator('#qa-upload').setInputFiles(qaUploadFile('清单.docx'));await expect.poll(()=>s.qa.drafts.length).toBe(1);await expect(page.locator('#qa-start')).toBeDisabled();expect(s.qa.answers).toEqual([]);
});
import {QaRecoveryCache} from '../src/qa-recovery-cache';
import {QaUploadJournal,qaUploadEnvelope,qaUploadContext,qaUploadMedia} from '../src/qa-upload-recovery';
import {UploadRecovery} from '../src/upload-recovery';
import {ownerId,projectId} from './project-qa-continuation-fixtures';
import {createHash} from 'node:crypto';
for(const kind of ['source','supplement'] as const)test(`QA restores a ${kind} upload before any question preparation without starting answers`,async({page})=>{
 const s=initial();s.qa.workspace.draft.materials=[structuredClone(s.qa.workspace.prospectus!.asset)];await installQaUpload11th(page,s);await page.goto(qaUploadUrl);
 const entries=new Map<string,string>(),storage={get length(){return entries.size;},key:(i:number)=>[...entries.keys()][i]??null,getItem:(k:string)=>entries.get(k)??null,setItem:(k:string,v:string)=>{entries.set(k,v)},removeItem:(k:string)=>{entries.delete(k)}};
 const base={revision:0,draft:structuredClone(s.qa.workspace.draft)},file=qaUploadFile(kind==='source'?'恢复的问题清单.docx':'恢复的补充材料.xlsx');
 const declaration={filename:file.name,role:'other' as const,media_type:qaUploadMedia(file.name,kind)!,byte_size:file.buffer.length,sha256:createHash('sha256').update(file.buffer).digest('hex')};
 expect(new QaRecoveryCache(ownerId,projectId,storage).save(base,null).status).toBe('valid');
 const e=qaUploadEnvelope(ownerId,projectId,kind,base,[declaration]);expect(new QaUploadJournal(ownerId,projectId,storage).save(e,null).status).toBe('valid');
 const core=new UploadRecovery({} as any,ownerId,projectId,'qa-'+kind,()=>true,{store:storage});core.begin(declaration,qaUploadContext(e,0),e.items[0].id);
 await page.evaluate(values=>{for(const[k,v]of values)localStorage.setItem(k,v);},[...entries]);await page.reload();
 const row=page.locator('[data-qa-upload-id]');await expect(row).toContainText(file.name);expect(s.uploads.size).toBe(0);expect(s.qa.drafts).toEqual([]);expect(s.qa.answers).toEqual([]);
 await row.locator('[data-qa-upload-action="resume"]').click();await expect(row.locator('[data-qa-upload-reselect]')).toBeEnabled();await row.locator('[data-qa-upload-reselect]').setInputFiles(file);
 await expect(row).toHaveCount(0);await expect.poll(()=>s.qa.drafts.length).toBe(1);expect(s.qa.prepares).toEqual([]);expect(s.qa.answers).toEqual([]);
 await page.reload();if(kind==='source')await expect(page.locator('#qa-start')).toBeEnabled();else await expect(page.locator('#qa-start')).toBeDisabled();
 expect(s.qa.answers).toEqual([]);expect(s.qa.errors).toEqual([]);expect(s.qa.unexpected).toEqual([]);
});
