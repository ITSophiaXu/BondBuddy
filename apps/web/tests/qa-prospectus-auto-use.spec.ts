import {test,expect,type Page} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {ProspectusVersions} from '@bondbuddy/contracts';
import {fixture,install,route,historical} from './qa-result-next-fixtures';
import {oldArtifact,newMaterial,projectId,now,assertFixture} from './project-qa-continuation-fixtures';

// Real QA page and upload client, synthetic HTTP only; no model, database or billing.
const filename='合成本项目募集说明书.docx';
async function setup(page:Page,options:{first?:boolean;dropSelection?:boolean;conflict?:boolean;failUpload?:boolean;inline?:boolean;convertDoc?:boolean}={}){
 const s=fixture();s.allowUploads=true;
 const old=structuredClone(s.workspace.prospectus!);
 s.workspace.draft.materials=options.first?[structuredClone(newMaterial)]:[structuredClone(oldArtifact),structuredClone(newMaterial)];
 if(options.first)s.workspace.prospectus=null;
 const before=structuredClone(s.workspace.runs);
 const versions:ProspectusVersions={project_id:projectId,current_version_id:options.first?null:old.version_id,selection_revision:options.first?0:4,inactive_material_ids:[],versions:options.first?[]:[{version_id:old.version_id,sequence:4,origin:'generated',filename:old.filename,sha256:oldArtifact.pin.sha256,created_at:now,material_id:null,material_version:null,artifact_id:oldArtifact.kind==='artifact'?oldArtifact.pin.artifact_id:null,artifact_version:4,revision_artifact_id:null,run_id:historical(s).run_id}]};
 const selections:Record<string,unknown>[]=[],receipts=new Map<string,ProspectusVersions>();
 let drop=!!options.dropSelection,conflict=!!options.conflict,failUpload=!!options.failUpload;
 await install(page,s);
 await page.route('**/materials/uploads/*/complete',async r=>{
  if(failUpload){return r.fulfill({status:503,json:{code:'DATA_UNAVAILABLE'}});}
  if(options.convertDoc&&s.uploadMaterial?.media_type==='application/msword'){
   const raw=s.uploadMaterial;s.uploadMaterial={...raw,filename:raw.filename.replace(/\.doc$/i,'.docx'),media_type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',sha256:'b'.repeat(64),byte_size:120,source_document:{filename:raw.filename,media_type:'application/msword',sha256:raw.sha256,byte_size:raw.byte_size,converter_version:'legacy-docx-v1'}};
   const m=s.uploadMaterial;s.workspace.materials.push({filename:m.filename,source_document:m.source_document,asset:{kind:'material',pin:{source_project_id:projectId,material_id:m.material_id,material_version:m.material_version,sha256:m.sha256}}});return r.fulfill({json:m});
  }
  return r.fallback();
 });
 await page.route(`**/api/v1/projects/${projectId}/prospectus-versions**`,async r=>{
  const m=s.uploadMaterial;
  if(m&&!versions.versions.some(v=>v.material_id===m.material_id))versions.versions.unshift({...(m.source_document?.media_type==='application/msword'?{source_document:m.source_document}:{}),version_id:'prospectus-new',sequence:5,origin:'upload',filename:m.filename,sha256:m.sha256,created_at:now,material_id:m.material_id,material_version:m.material_version,artifact_id:null,artifact_version:null,revision_artifact_id:null,run_id:null});
  if(r.request().method()==='POST'){
   const request=r.request().postDataJSON();selections.push(request);
   const receipt=receipts.get(request.request_id);if(receipt)return r.fulfill({json:receipt});
   if(conflict){conflict=false;versions.selection_revision++;return r.fulfill({status:409,json:{code:'INPUT_REVISION_CONFLICT'}});}
   expect(request).toMatchObject({expected_selection_revision:versions.selection_revision,version_id:'prospectus-new'});
   versions.current_version_id=request.version_id;versions.selection_revision++;
   const asset=s.workspace.materials.find(row=>row.asset.kind==='material'&&row.asset.pin.material_id===m!.material_id)!.asset;
   s.workspace.prospectus={project_id:projectId,version_id:request.version_id,selection_revision:versions.selection_revision,sequence:5,filename:m!.filename,asset:structuredClone(asset)};
   receipts.set(request.request_id,structuredClone(versions));
   if(drop){drop=false;return r.abort('connectionreset');}
  }
  return r.fulfill({json:versions});
 });
 await page.goto(route(null));if(!options.inline){await page.locator('#qa-manage-prospectus').click();
 await expect(page.locator('#qa-prospectus-panel')).toContainText('上传成功后自动用于本轮问答');}
 return {s,before,selections,versions,resumeUpload:()=>{failUpload=false;}};
}
async function upload(page:Page){await page.locator('#prospectus-version-file').setInputFiles({name:filename,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:Buffer.from('Synthetic prospectus only.')});}
async function selected(page:Page){
 await expect(page.locator('#qa-prospectus-panel')).toHaveCount(0);
 await expect(page.locator('.qa-prospectus-row')).toContainText(filename);
 await expect(page.locator('.qa-prospectus-row')).toContainText('已纳入本轮材料');
 await expect(page.locator('#qa-select-prospectus')).toHaveCount(0);
 await expect(page.locator('#qa-start')).toBeEnabled();
}
test.afterEach(async({page})=>assertFixture(page));

for(const first of [true,false])test(`${first?'first upload':'replacement upload'} becomes the QA input without a second click`,async({page})=>{
 const {s,before,selections}=await setup(page,{first});
 const original=structuredClone(s.workspace.draft);
 await upload(page);await selected(page);
 expect(selections).toHaveLength(1);expect(s.uploads).toHaveLength(1);expect(s.uploadBytes).toBe(1);
 expect(s.answers).toEqual([]);expect(s.prepares).toEqual([]);expect(s.workspace.runs).toEqual(before);
 await page.locator('#qa-save').click();
 await expect.poll(()=>s.drafts.length).toBe(1);
 expect(s.drafts[0].draft).toEqual({...original,materials:[s.workspace.prospectus!.asset,newMaterial]});
 await page.reload();await expect(page.locator('.qa-prospectus-row')).toContainText('已纳入本轮材料');
 expect(s.workspace.runs).toEqual(before);expect(s.answers).toEqual([]);
});

test('lost selection receipt is retried once with the same request and no second upload',async({page})=>{
 const {s,selections}=await setup(page,{dropSelection:true});await upload(page);
 await expect(page.locator('#retry-prospectus-selection')).toBeEnabled();
 await expect(page.getByRole('button',{name:'使用此版继续',exact:true})).toHaveCount(0);
 await page.locator('.qa-modal [data-close]').click();await expect(page.locator('#qa-prospectus-panel')).toBeVisible();
 await page.locator('#retry-prospectus-selection').click();await selected(page);
 expect(selections).toHaveLength(2);expect(selections[0]).toEqual(selections[1]);
 expect(s.uploads).toHaveLength(1);expect(s.uploadBytes).toBe(1);expect(s.answers).toEqual([]);
});

test('a failed QA refresh can synchronize the selected upload without selecting again',async({page})=>{
 const {s,selections}=await setup(page,{first:true});let failRead=true;
 await page.route(url=>url.pathname===`/api/v1/projects/${projectId}/qa`,async r=>{
  if(failRead&&selections.length){failRead=false;return r.fulfill({status:503,json:{code:'DATA_UNAVAILABLE'}});}
  return r.fallback();
 });
 await upload(page);await expect(page.locator('#retry-qa-prospectus-sync')).toBeVisible();
 await expect(page.locator('#prospectus-status')).toContainText('问答资料暂未同步');
 await page.locator('#retry-qa-prospectus-sync').click();await selected(page);
 expect(selections).toHaveLength(1);expect(s.uploadBytes).toBe(1);expect(s.answers).toEqual([]);
});

test('failed upload leaves the old input selected until the upload retry completes',async({page})=>{
 const {s,selections,versions,resumeUpload}=await setup(page,{failUpload:true});await upload(page);
 await expect(page.locator('#save-prospectus-version')).toBeEnabled({timeout:15000});
 expect(selections).toEqual([]);expect(versions.current_version_id).toBe('prospectus-v4');
 resumeUpload();await page.locator('#save-prospectus-version').click();await selected(page);
 expect(s.uploads).toHaveLength(1);expect(s.uploadBytes).toBe(1);expect(selections).toHaveLength(1);
});

test('a concurrent selection is surfaced instead of silently overriding it',async({page})=>{
 const {s,selections,versions}=await setup(page,{conflict:true});await upload(page);
 await expect(page.locator('#prospectus-status')).toContainText('采用未完成');
 await expect(page.locator('#qa-prospectus-panel')).toBeVisible();expect(versions.current_version_id).toBe('prospectus-v4');
 expect(selections).toHaveLength(1);expect(s.answers).toEqual([]);
 await page.locator('[data-prospectus-history-summary]').click();
 await page.locator('[data-use-version="prospectus-new"]').click();await selected(page);
 expect(selections).toHaveLength(2);expect(s.uploadBytes).toBe(1);
});

for(const width of [1440,390])test(`selected prospectus modal remains readable at ${width}`,async({page})=>{
 await page.setViewportSize({width,height:960});await setup(page,{first:true});await upload(page);await selected(page);
 await page.locator('#qa-manage-prospectus').click();await expect(page.locator('.prospectus-current-file')).toContainText(filename);
 await expect(page.getByRole('button',{name:'使用此版继续',exact:true})).toHaveCount(0);
 expect(await page.locator('.qa-modal').evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
 const dir=process.env.BB_UX_EVIDENCE_DIR;if(dir){await mkdir(dir,{recursive:true});await page.screenshot({path:join(dir,`implementation-${width}.png`)});await page.locator('.qa-modal').screenshot({path:join(dir,`implementation-modal-${width}.png`)});
  const reference=await page.context().newPage();await reference.setViewportSize({width,height:960});await reference.goto('/@fs/'+fileURLToPath(new URL('../../../product-prototype/public/qa-prospectus.html',import.meta.url)).replaceAll('\\','/'));await reference.locator('.qa-modal').screenshot({path:join(dir,`prototype-modal-${width}.png`)});await reference.close();}
});

for(const width of [1440,390])for(const method of ['choose','drop'] as const)test(`main-page prospectus ${method} uses the shared upload surface at ${width}`,async({page})=>{
 await page.setViewportSize({width,height:960});const {s,selections}=await setup(page,{first:true,inline:true});
 for(const id of ['qa-prospectus-upload','qa-upload']){const host=page.locator('[data-upload-picker]').filter({has:page.locator('#'+id)});await expect(host).toHaveClass(/bb-upload-picker--standard/);await expect(host).toContainText('或将文件拖到这里');expect((await host.boundingBox())!.height).toBeGreaterThanOrEqual(112);}
 await expect(page.locator('.qa-page')).not.toContainText(/¥120|12,000|整份固定/);await expect(page.locator('#qa-prospectus-panel')).toHaveCount(0);
 const file={name:filename,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:Buffer.from('Synthetic prospectus only.')};
 if(method==='choose')await page.locator('#qa-prospectus-upload').setInputFiles(file);
 else{const data=await page.evaluateHandle(({name,bytes})=>{const d=new DataTransfer();d.items.add(new File([bytes],name));return d;},{name:filename,bytes:file.buffer.toString()});await page.locator('#qa-prospectus-upload').evaluate((input,data)=>input.closest('[data-upload-picker]')!.dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:data})),data);await data.dispose();}
 await selected(page);expect(s.uploads).toHaveLength(1);expect(s.uploadBytes).toBe(1);expect(selections).toHaveLength(1);expect(s.answers).toEqual([]);expect(s.prepares).toEqual([]);
 await expect(page.locator('#qa-prospectus-upload')).toBeEnabled();await expect(page.locator('#qa-manage-prospectus')).toBeEnabled();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});

test('QA version picker rejects a saved PDF without changing the current prospectus',async({page})=>{
 const x=await setup(page,{inline:true});const old=x.versions.versions[0];x.versions.versions.push({...old,version_id:'old-pdf',sequence:1,filename:'旧募集说明书.pdf'});
 await page.locator('#qa-manage-prospectus').click();await page.locator('[data-prospectus-history-summary]').click();await page.locator('[data-use-version="old-pdf"]').click();
 await expect(page.locator('#qa-prospectus-panel [role=alert]')).toContainText('仅支持 Word（.docx）');expect(x.selections).toEqual([]);expect(x.versions.current_version_id).toBe(old.version_id);
});

for(const width of [1440,390])test('inline QA prospectus progress reuses update file rows at '+width,async({page})=>{
 await page.setViewportSize({width,height:1000});const x=await setup(page,{first:true,inline:true});let release!:()=>void;const gate=new Promise<void>(r=>release=r);let waiting=false;
 await page.route('**/materials/uploads/*/complete',async r=>{waiting=true;await gate;await r.fallback();});
 const long='合成示例_某某城市建设发展集团有限公司2026年度债券募集说明书及附注_长文件名.docx';
 await page.locator('#qa-prospectus-upload').setInputFiles({name:long,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:Buffer.from('Synthetic upload progress only.')});
 await expect.poll(()=>waiting).toBe(true);const row=page.locator('#qa-prospectus-inline-upload .material-file-row.bb-upload-file');await expect(row).toBeVisible();await expect(row).toContainText(long);await expect(page.locator('.qa-modal:visible')).toHaveCount(0);
 await expect(row.locator('.file-upload-progress')).toHaveCount(1);await expect(row.locator('progress')).not.toHaveAttribute('value');await expect(row.locator('.material-file-status')).toContainText(/确认|保存/);await expect(page.locator('#qa-upload')).toBeDisabled();await expect(page.locator('#qa-start')).toBeDisabled();
 expect(await row.evaluate(n=>getComputedStyle(n).textAlign)).toBe('left');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 const dir=process.env.BB_QA_PROGRESS_EVIDENCE_DIR;if(dir){await mkdir(dir,{recursive:true});await page.screenshot({path:join(dir,'inline-saving-'+width+'.png'),fullPage:true});await row.screenshot({path:join(dir,'inline-row-'+width+'.png')});
 const ref=await page.context().newPage();await ref.setViewportSize({width,height:1000});await ref.goto('/@fs/'+fileURLToPath(new URL('../../../product-prototype/public/qa-materials.html',import.meta.url)).replaceAll('\\','/'));await ref.locator('[data-show="progress"]').first().click();const expected=ref.locator('[data-view="progress"] .material-file-row');await expect(expected).toBeVisible();const size=await row.boundingBox();await expected.evaluate((n,w)=>{n.style.width=w+'px';n.style.maxWidth='none';},size!.width);await expected.screenshot({path:join(dir,'prototype-row-'+width+'.png')});const metrics=(n:Element)=>{const s=getComputedStyle(n),title=getComputedStyle(n.querySelector('strong')!);return {padding:s.padding,border:s.border,borderRadius:s.borderRadius,background:s.backgroundColor,titleSize:title.fontSize,titleWeight:title.fontWeight};};expect(await row.evaluate(metrics)).toEqual(await expected.evaluate(metrics));await ref.close();}
 release();await expect(page.locator('#qa-prospectus-inline-upload')).toBeEmpty();await expect(page.locator('.qa-prospectus-row')).toContainText(long);await expect(page.locator('#qa-upload')).toBeEnabled();expect(x.s.uploads).toHaveLength(1);expect(x.selections).toHaveLength(1);expect(x.s.answers).toEqual([]);
});
test('inline QA prospectus failure retries the original upload without opening a modal',async({page})=>{
 const x=await setup(page,{first:true,inline:true,failUpload:true});await page.locator('#qa-prospectus-upload').setInputFiles({name:filename,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:Buffer.from('Synthetic upload retry only.')});
 await expect(page.locator('#save-prospectus-version')).toBeEnabled({timeout:15000});await expect(page.locator('#qa-prospectus-inline-upload .material-file-row')).toBeVisible();await expect(page.locator('.qa-modal:visible')).toHaveCount(0);expect(x.selections).toEqual([]);
 x.resumeUpload();await page.locator('#save-prospectus-version').click();await selected(page);expect(x.s.uploads).toHaveLength(1);expect(x.s.uploadBytes).toBe(1);expect(x.selections).toHaveLength(1);
});

for(const width of [1440,390])test('DOC prospectus becomes a canonical QA source and retains original download '+width,async({page})=>{
 await page.setViewportSize({width,height:1000});const x=await setup(page,{first:true,inline:true,convertDoc:true});
 await page.locator('#qa-prospectus-upload').setInputFiles({name:filename.replace('.docx','.doc'),mimeType:'application/msword',buffer:Buffer.from('Synthetic DOC transport, conversion is mocked')});await selected(page);
 await expect(page.locator('.qa-prospectus-row').getByRole('link',{name:'下载 DOC 原件'})).toBeVisible();expect(x.s.workspace.prospectus!.asset.pin.sha256).toBe('b'.repeat(64));
 await page.locator('#qa-save').click();await expect.poll(()=>x.s.drafts.length).toBe(1);await page.reload();await expect(page.locator('.qa-prospectus-row').getByRole('link',{name:'下载转换稿'})).toBeVisible();expect(x.s.answers).toEqual([]);expect(x.s.prepares).toEqual([]);expect(x.s.uploads).toHaveLength(1);
});
