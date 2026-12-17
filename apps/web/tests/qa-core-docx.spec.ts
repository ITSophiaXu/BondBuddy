import {test,expect} from '@playwright/test';
import {mkdir} from 'node:fs/promises';import {join} from 'node:path';
import {PROJECT_QA_LIST_PRICE} from '@bondbuddy/contracts';
import {qaUploadFixture,installQaUpload11th,qaUploadUrl,qaUploadFile,qaTransportWrites} from './qa-upload-11th-fixtures';
import {source} from './project-qa-continuation-fixtures';
function initial(){const s=qaUploadFixture();s.lostPut=false;s.completeUnavailable=false;s.qa.workspace.draft={preparation_id:null,questions:[],materials:[],requirements:'',use_knowledge:false};s.qa.workspace.runs=[];s.qa.workspace.price=PROJECT_QA_LIST_PRICE;return s;}
for(const width of [1440,390])test('core PDF picker/drop rejection and supplementary PDF acceptance '+width,async({page})=>{
 const s=initial();await installQaUpload11th(page,s);await page.setViewportSize({width,height:960});await page.goto(qaUploadUrl);
 for(const selector of ['#qa-upload','#qa-prospectus-upload']){
  await expect(page.locator(selector)).toHaveAttribute('accept','.doc,.docx');await page.locator(selector).setInputFiles(qaUploadFile('扫描清单.PDF'));
  await expect(page.locator('.qa-page')).toContainText('暂不支持 PDF');expect(qaTransportWrites(s)).toEqual([]);
  const data=await page.evaluateHandle(()=>{const d=new DataTransfer();d.items.add(new File(['pdf'],'拖入的文件.pdf',{type:'application/pdf'}));return d;});
  await page.locator(selector).evaluate((input,data)=>input.closest('[data-upload-picker]')!.dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:data})),data);await data.dispose();
  await expect(page.locator('.qa-page')).toContainText('转换为 .docx');expect(qaTransportWrites(s)).toEqual([]);
 }
 await page.locator('#qa-supplement').setInputFiles(qaUploadFile('补充财务报告.pdf'));await expect.poll(()=>s.qa.drafts.length).toBe(1);await expect(page.locator('.qa-reference-panel')).toContainText('补充财务报告.pdf');expect(s.qa.answers).toEqual([]);expect(s.qa.prepares).toEqual([]);
});
for(const core of ['source','prospectus'] as const)test('saved PDF '+core+' cannot start a new answer',async({page})=>{
 const s=initial(),p=s.qa.workspace.prospectus!;s.qa.workspace.draft.source=structuredClone(source);s.qa.workspace.draft.materials=[structuredClone(p.asset)];
 s.qa.workspace.materials.push({filename:core==='source'?'旧清单.pdf':'清单.docx',asset:structuredClone(source)});if(core==='prospectus')p.filename='旧募集书.pdf';
 await installQaUpload11th(page,s);await page.goto(qaUploadUrl);await expect(page.locator('#qa-start')).toBeDisabled();await expect(page.locator('#qa-required-material')).toContainText('仅支持 Word（.docx）');expect(s.qa.answers).toEqual([]);
});
for(const width of [1440,390,320])for(const state of ['empty','source','prospectus','both'])test('upload layout '+state+' '+width,async({page})=>{
 const s=initial(),p=s.qa.workspace.prospectus!;p.filename='合成示例_某某投资发展集团有限公司2026年度债券募集说明书及财务附注_用于核对超长文件名换行.docx';
 if(state==='source'||state==='both'){s.qa.workspace.draft.source=structuredClone(source);s.qa.workspace.materials.push({filename:'合成示例_项目问答问题清单及补充核查事项.docx',asset:structuredClone(source)});}
 if(state==='prospectus'||state==='both')s.qa.workspace.draft.materials=[structuredClone(p.asset)];else s.qa.workspace.prospectus=null;
 await installQaUpload11th(page,s);await page.setViewportSize({width,height:1000});await page.goto(qaUploadUrl);
 const cards=page.locator('.qa-input-documents>.qa-input-card');await expect(cards).toHaveCount(2);
 const rows=await cards.evaluateAll(nodes=>nodes.map(node=>Array.from(node.children).map(e=>{const b=e.getBoundingClientRect();return {x:b.x,y:b.y,align:getComputedStyle(e).textAlign};})));
 for(const card of rows){for(const i of [0,1,3,4])expect(card[i].align).toBe('left');expect(card[0].x).toBeCloseTo(card[1].x,0);expect(card[1].x).toBeCloseTo(card[3].x,0);}
 if(width===1440)for(let i=0;i<5;i++)expect(Math.abs(rows[0][i].y-rows[1][i].y)).toBeLessThanOrEqual(1);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 const dir=process.env.BB_QA_LAYOUT_EVIDENCE_DIR;if(dir){await mkdir(dir,{recursive:true});await page.screenshot({path:join(dir,state+'-'+width+'.png'),fullPage:true});}
 expect(qaTransportWrites(s)).toEqual([]);expect(s.qa.unexpected).toEqual([]);
});
