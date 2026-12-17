import './upload-ux.css';
import './upload-progress.css';
import {uploadActivity,uploadTransfer,uploadProgressHtml,uploadFileRowHtml,type FileUploadProgress} from './upload-progress';
import {billingRecoveryHeaders} from './billing-recovery-wire.js';
import {qaCoreUploadIssue,qaCoreDocumentIssue,legacyOfficeUploadFormat,legacyOfficeUploadMessage} from '@bondbuddy/contracts';
import {serializeInt64} from '@bondbuddy/contracts';
import {int64} from '@bondbuddy/contracts';
import {formatPoints} from '@bondbuddy/contracts';
import {isAutomaticCharge,displayCharge} from './commerce';
import {bindUploadPickers,uploadPicker} from './upload-picker';
import {UserFacingError} from './user-facing-error.js';
import {reportBlocks,reportBlockHtml} from './review-report-document';

import {QA_HISTORY_CAPABILITY,PROJECT_QA_LIST_PRICE,OUTCOME_PRICE_VERSION,isOutcomePriceVersion,isAutomaticPriceVersion,qaProspectusIssue,MARKET_LABELS,MARKET_OFFERINGS,OFFERING_LABELS,QaWorkspaceSchema,qaSchemas,type QaWorkspace,type QaDraft,type QaRun,type ProjectFileAsset} from './billing-types.js';
import {Value} from '@sinclair/typebox/value';
import {ApiClient,ApiError,friendlyError,type Dto} from './api';
import {ProspectusPanel} from './prospectus-panel';
import {ProjectEntry} from './project-entry';
import {prototypeIcon} from './prototype-design';
import {ArtifactDownloads,artifactFilename} from './artifact-download';
import {esc,date} from './ui';
import {runStateLabel} from './review-state';
import {withProjectContext,navigationProjectContext,projectWorkHref} from './project-navigation';
import {QaRecoveryJournal} from './qa-recovery-journal';
import {QaRecoveryCache,type QaRecoveryValue,type QaRecoveryPending} from './qa-recovery-cache';
import {qaAssetKey as key,qaSameDraft,qaPreparationFor,qaFollowupFor} from './qa-continuation';
import {UploadRecovery,UploadRecoveryNeedsFileError} from './upload-recovery';
import {QaUploadJournal,qaUploadEnvelope,qaUploadContext,qaUploadRecordMatches,qaUploadAsset,qaUploadMaterialMatches,qaUploadExpected,qaUploadSame,qaUploadMedia,qaUploadAccept,qaUploadFormats,qaUploadIssue,type QaUploadEnvelope,type QaUploadKind} from './qa-upload-recovery';
import {QaReferenceMaterials,qaReferenceSummary,qaMaterialConversion} from './qa-reference-materials';
import './file-workspace.css';
import './project-qa-workspace.css';
import {cny,isCnyPrice,displayPrice,scopeReady,scopeLinesHtml,scopeLifecycleHtml,scopeStatusLabel,guardScopeExpiry} from './commerce';

const preparationWarning=(warning:string)=>warning==='没有找到明确的问题编号或问句。请根据原文选择问题段落后开始。'?'暂未能整理出可回答的问题，请检查清单正文或更换文件后重试。':warning==='识别到超过 200 个候选问题，请分批处理或调整范围。'?'清单超过本轮 200 题上限，请拆分文件后重新上传。':warning;
const steps=['上传问题清单与项目材料','开始回答','下载回填文档'];
const terminal=new Set(['succeeded','failed','cancelled','rejected','test_completed']);
const wordScope='保留完整原问题清单，仅回填本轮所选问题，不会自动合并历史答案。';
const noAcceptance=new Set(['INPUT_REVISION_CONFLICT','PROJECT_RUN_ACTIVE','CREDITS_INSUFFICIENT','QUOTE_CHANGED','INPUT_REQUIRED','MATERIAL_UNREADABLE']);

export class ProjectQaWorkspace {
 private fileProgress=new Map<string,FileUploadProgress>();private preparingUpload?:File;
 private get unitPoints(){return this.state?.price.points??PROJECT_QA_LIST_PRICE.points;}
 private priceText(points:string|number|bigint){return displayCharge(this.state?.price,points);}
 private pendingPrice(pending:QaRecoveryPending|undefined){return pending?.kind==='answer'?isOutcomePriceVersion(pending.request.price_version)&&!isAutomaticPriceVersion(pending.request.price_version)?cny(pending.request.expected_points):formatPoints(pending.request.expected_points)+' 积分':'包含在回复任务内';}
 private controller=new AbortController();
 private entry?:ProjectEntry;
 private state?:QaWorkspace;
 private server?:QaWorkspace;
 private project?:Dto<'ProjectResponse'>;
 private busy=false;
 private dirty=false;
 private timer?:ReturnType<typeof setTimeout>;
 private dialog?:HTMLDialogElement;
 private downloads=new ArtifactDownloads();
 private cache?:QaRecoveryCache;
 private journal?:QaRecoveryJournal;
 private journalChoices:QaRecoveryValue[]=[];
 private detachedPending=false;
 private cached:QaRecoveryValue|null=null;
 private pending?:QaRecoveryPending;
 private needsKnowledgeChoice=false;
 private sourceRun?:string;
 private cacheProblem='';
 private foreign?:QaRecoveryValue;
 private conflict=false;
 private message='';
 private readProblem='';
 private followup=new Map<string,Set<string>>();
 private followupOpen=new Set<string>();
 private answerDisclosures=new Map<string,Map<string,boolean>>();
 private uploadJournal?:QaUploadJournal;
 private uploadCore=new Map<QaUploadKind,UploadRecovery>();
 private uploadEnvelopes:QaUploadEnvelope[]=[];
 private uploadFiles=new Map<string,File>();
 private uploadErrors=new Map<string,string>();
 private uploadNeedsFile=new Set<string>();
 private uploadProblem='';
 private selectionIssues=new Map<QaUploadKind,string>();
 private uploadSelections:{kind:QaUploadKind;name:string;message:string}[]=[];
 private references=new QaReferenceMaterials();
 private questionsOpen=false;
 private prospectusPanel?:ProspectusPanel;
 private prospectusSelectionIssue='';

 private storageChanged=()=>{
  if(!this.cache||!this.state||!this.live())return;
  if(this.cacheMatches()){this.scanUploads();this.paint();return;}
  this.cacheProblem='恢复记录已在其他页面更改。当前问题、材料与原请求仍留在本页，请重新读取并核对已有记录。';
  if(this.pending)this.detachedPending=true;
  this.message=this.cacheProblem;this.dialog?.close();this.paint();
 };
 private cacheMatches(){
  const stored=this.cache?.read();
  return stored?.status==='empty'?this.cached===null:stored?.status==='valid'&&JSON.stringify(stored.value)===JSON.stringify(this.cached);
 }
 private async loadLocalPreparation(){
  const id=this.state!.draft.preparation_id;
  if(!id||this.state!.runs.some(run=>run.run_id===id))return;
  const extra=await this.request<QaWorkspace>('GET','?run_id='+encodeURIComponent(id));
  if(!Value.Check(QaWorkspaceSchema,extra))throw new ApiError(0,'DATA_UNAVAILABLE');
  this.state!.runs=[...this.state!.runs,...extra.runs.filter(run=>!this.state!.runs.some(old=>old.run_id===run.run_id))];
 }

 constructor(private api:ApiClient,private shell:(html:string,section:string)=>void,private current:()=>boolean,private id?:string,private owner?:string){window.addEventListener('storage',this.storageChanged);}
 private live(){return this.current()&&!this.controller.signal.aborted;}
 private href(extra:Record<string,string>={}){return '#qa?'+withProjectContext(new URLSearchParams({project:this.id!,...extra}));}
 private filesHref(){return projectWorkHref('files',navigationProjectContext(location.hash)?.projectId??this.id!)+'?folder=4.2';}
 private selectedRun(){return new URLSearchParams(location.hash.split('?')[1]).get('run');}
 private currentRun(){const id=this.selectedRun();return this.state?.runs.find(r=>r.run_id===id);}
 private query(){const run=this.selectedRun();return run?'?run_id='+encodeURIComponent(run):'';}
 private locked(){return !!this.pending||this.conflict||!!this.cacheProblem||!!this.journalChoices.length;}
 get hasUnconfirmed(){return !!this.prospectusPanel?.hasUnconfirmed||this.busy||!!this.uploadSelections.length||!!this.cacheProblem||!!this.state&&(this.dirty||!!this.pending)&&!this.cacheMatches();}
 async beforeLeave(){
  if(this.prospectusPanel&&!await this.prospectusPanel.beforeLeave())return false;
  if(this.busy)return false;
  if(this.uploadSelections.length){
   const leave=await new Promise<boolean>(resolve=>{
    const d=this.modal('离开前核对本机选择','<p>这些本机文件选择尚未保存，离开后需要重新选择。服务器已收到的文件和可恢复的原请求会保留。</p><button data-telemetry-id="project-qa-workspace.button-001" class="btn secondary" data-stay>留在本页</button><button data-telemetry-id="project-qa-workspace.button-002" class="btn primary" data-leave>移除本机选择并离开</button>');
    let confirmed=false;d.querySelector('[data-stay]')!.addEventListener('click',()=>d.close());
    d.querySelector('[data-leave]')!.addEventListener('click',()=>{confirmed=true;d.close();});
    d.addEventListener('close',()=>resolve(confirmed),{once:true});
   });
   if(!leave)return false;this.uploadSelections=[];
  }
  if(!this.state||!this.id)return true;
  if(this.pending)return this.verifyCache();
  if(this.dirty)return this.persist();
  return true;
 }
 dispose(){window.removeEventListener('storage',this.storageChanged);this.controller.abort();this.entry?.dispose();this.prospectusPanel?.dispose();clearTimeout(this.timer);this.dialog?.remove();this.downloads.dispose();}
 private error(e:unknown,operation:'read'|'save'|'download'|'submit'|'action'='action'){return friendlyError(e,operation);}
 private statusText(){return [this.message,this.readProblem].filter(Boolean).join(' ');}
 private syncStatus(){const node=document.querySelector('#project-qa-status');if(node)node.textContent=this.statusText();}
 private status(text:string){this.message=text;this.syncStatus();}
 private request<T>(method:'GET'|'POST',suffix:string,body?:unknown,headers:Record<string,string>={}){return this.api.request<T>(method,`/projects/${encodeURIComponent(this.id!)}/qa${suffix}`,body,{...headers,[QA_HISTORY_CAPABILITY.header]:QA_HISTORY_CAPABILITY.value},this.controller.signal);}
 private async read(){const value=await this.request<QaWorkspace>('GET',this.query());if(!Value.Check(QaWorkspaceSchema,value))throw new ApiError(0,'DATA_UNAVAILABLE');return value;}
 private snapshot():QaRecoveryValue{return {revision:this.state!.revision,draft:structuredClone(this.state!.draft),...(this.needsKnowledgeChoice?{needsKnowledgeChoice:true}:{}),...(this.sourceRun?{sourceRun:this.sourceRun}:{}),...(this.pending?{pending:structuredClone(this.pending)}:{})};}
 private cacheError(status:string){
  this.cacheProblem=status==='conflict'?'另一页面已更改本机准备记录。请重新读取并核对两份内容，当前输入仍留在页面。':status==='invalid'?'本机恢复记录无法核实。当前输入仍留在页面，请保留内容并联系支持。':'本机恢复记录暂时无法保存。请允许浏览器保存本站数据后重试；确认保存前无法提交任务。';
  this.status(this.cacheProblem);
 }
 private persist(){
  const value=this.snapshot();
  const retained=value.pending?this.journal?.retain(value):undefined;
  if(retained&&retained.status!=='valid'){this.cacheError(retained.status);if(this.live()&&this.project)this.paint();return false;}
  if(this.detachedPending&&this.pending){this.cacheProblem='';return retained?.status==='valid';}
  const result=this.cache?.save(value,this.cached);
  if(result?.status==='valid'){this.cached=result.value;this.cacheProblem='';return true;}
  this.cacheError(result?.status??'unavailable');if(this.live()&&this.project)this.paint();return false;
 }
 private verifyCache(){
  // Compare and read back the complete immutable pending body before any retry.
  return this.persist();
 }
 private changed(){
  if(this.pending)return;
  this.dirty=true;this.persist();
  this.syncActions();
 }
 private syncActions(){
  const blocked=this.busy||this.locked()||this.hasUploads()||!!this.prospectusPanel?.hasUnconfirmed;
  const controls=document.querySelector<HTMLFieldSetElement>('#qa-preparation-controls');
  if(controls)controls.disabled=this.busy||this.locked();
  const upload=document.querySelector<HTMLInputElement>('#qa-upload'),history=document.querySelector<HTMLSelectElement>('#qa-history');
  if(upload)upload.disabled=blocked;
  const prospectusUpload=document.querySelector<HTMLInputElement>('#qa-prospectus-upload'),manageProspectus=document.querySelector<HTMLButtonElement>('#qa-manage-prospectus');
  if(prospectusUpload)prospectusUpload.disabled=blocked;
  if(manageProspectus)manageProspectus.disabled=blocked;
  if(history)history.disabled=blocked;
  const badge=document.querySelector<HTMLElement>('[data-qa-prospectus-badge]');if(badge)badge.textContent=this.prospectusPanel?.busy?'募集说明书上传中':'缺少募集说明书';
  const required=document.querySelector<HTMLElement>('#qa-required-material');if(required&&this.prospectusIssue())required.textContent=this.prospectusIssue()!;
  for(const id of ['qa-supplement','qa-select-prospectus','qa-refresh-materials']){const el=document.getElementById(id) as HTMLButtonElement|HTMLInputElement|null;if(el)el.disabled=blocked;}
   document.querySelectorAll<HTMLButtonElement>('[data-qa-upload-action]').forEach(button=>{const envelope=this.uploadEnvelopes.find(e=>e.items.some(i=>i.id===button.dataset.operation)),index=envelope?.items.findIndex(i=>i.id===button.dataset.operation)??-1;button.disabled=this.busy||!!this.pending||!envelope||index<0||index>0&&!envelope.items[index-1].applied;});
   document.querySelectorAll<HTMLInputElement|HTMLButtonElement>('[data-qa-upload-reselect],[data-qa-upload-stop]').forEach(control=>control.disabled=this.busy||!!this.pending);
  const run=this.currentRun(),follow=run?.operation==='answer'?qaFollowupFor(run,this.state!.runs,this.id!):undefined;
  document.querySelectorAll<HTMLButtonElement>('#qa-view-missing,#qa-prepare-next').forEach(button=>button.disabled=this.busy||this.locked()||!follow||!!follow.error);
  const unavailable=this.state!.draft.materials.some(a=>!this.state!.materials.some(m=>key(a)===key(m.asset)));
  const save=document.querySelector<HTMLButtonElement>('#qa-save'),start=document.querySelector<HTMLButtonElement>('#qa-start');
  if(save)save.disabled=blocked;
  if(start)start.disabled=blocked||!!this.prospectusIssue()||unavailable||(!this.state!.draft.source&&!this.state!.draft.questions.length)||(!this.state!.draft.source&&!!qaPreparationFor(this.state!.draft,this.state!.runs,this.id!).error);
 }
 private adoptLocal(value:QaRecoveryValue){
  this.state!.draft=structuredClone(value.draft);this.state!.revision=value.revision;
  this.pending=value.pending?structuredClone(value.pending):undefined;
  // Retain legacy flags only on immutable requests awaiting acknowledgement.
  this.needsKnowledgeChoice=!!value.pending&&value.needsKnowledgeChoice===true;this.sourceRun=value.sourceRun;
  this.dirty=!!value.sourceRun||!qaSameDraft(value.draft,this.server!.draft)||value.revision!==this.server!.revision;
 }
 private restore(fresh:QaWorkspace){
  this.state=structuredClone(fresh);this.server=structuredClone(fresh);
  const saved=this.cache!.read();
  if(saved.status==='empty'){this.cached=null;return;}
  if(saved.status!=='valid'){this.cacheError(saved.status);return;}
  this.cached=saved.value;this.adoptLocal(saved.value);
  if(!this.pending&&saved.value.revision!==fresh.revision){
   this.conflict=true;this.message='本机准备与服务器版本不同。两份内容均已保留，请选择本轮采用哪一份。';
  }else if(!this.pending&&this.dirty)this.message='已恢复本机准备内容；尚未提交服务器或开始回答。';
 }
 private async act(fn:()=>Promise<void>,operation:'read'|'save'|'download'|'submit'|'action'='action'){
  if(this.busy)return;
  this.busy=true;
  const fields=[...document.querySelectorAll<HTMLInputElement|HTMLButtonElement|HTMLSelectElement|HTMLTextAreaElement>('.qa-page input,.qa-page button,.qa-page select,.qa-page textarea,.qa-modal input,.qa-modal button,.qa-modal select,.qa-modal textarea')].filter(n=>!n.closest('.bb-assistant')).map(n=>({n,disabled:n.disabled}));
  fields.forEach(x=>x.n.disabled=true);
  try{await fn();}catch(e){if(this.live()){this.status(this.error(e,operation==='read'||operation==='download'?operation:this.pending?this.pending.kind==='draft'?'save':'submit':operation));const status=this.dialog?.querySelector('[role=status]');if(status)status.textContent=this.error(e,operation==='read'||operation==='download'?operation:this.pending?this.pending.kind==='draft'?'save':'submit':operation);}}
  finally{this.busy=false;fields.forEach(x=>{if(x.n.isConnected)x.n.disabled=x.disabled;});if(this.live())this.syncActions();}
 }
 async render(){
  if(!this.id){
   this.entry=new ProjectEntry(this.api,this.shell,()=>this.live(),{section:'qa',title:'项目问答',eyebrow:'PROJECT Q&A',description:'先确认本项目募集说明书，再上传问题清单。结合项目资料逐题回答，缺少的材料会逐项列明。',steps,next:'下一步：确认项目资料',onNew:()=>this.newProject(),open:async id=>{if(this.live())location.hash='qa?project='+encodeURIComponent(id);}});
   await this.entry.render();return;
  }
  this.shell('<p role="status">正在读取项目问答…</p>','qa');
  try{
   const [project,fresh]=await Promise.all([this.api.project(this.id,this.controller.signal),this.read()]);
   if(!this.live())return;
   this.readProblem='';
   this.project=project;this.cache=new QaRecoveryCache(this.owner??'',this.id);this.journal=new QaRecoveryJournal(this.owner??'',this.id);this.restore(fresh);await this.loadLocalPreparation();this.scanJournal();
   this.uploadJournal=new QaUploadJournal(this.owner??'',this.id);
   if(this.owner)for(const kind of ['source','supplement'] as const)this.uploadCore.set(kind,new UploadRecovery(this.api,this.owner,this.id,`qa-${kind}`,()=>this.live()));
   this.scanUploads();this.prepareCurrentRun();if(this.live())this.paint();
  }catch(e){if(this.live()){
   this.shell(`<h1>项目问答暂时无法打开</h1><p role="alert">${esc(this.error(e,'read'))}</p><button data-telemetry-id="project-qa-workspace.button-003" class="btn primary" id="qa-retry-read">重新读取</button> <a data-telemetry-id="project-qa-workspace.a-004" href="#qa">重新选择项目</a>`,'qa');
   document.querySelector('#qa-retry-read')?.addEventListener('click',()=>{if(this.live())void this.render();},{once:true});
  }}
 }
 private header(){return `<header class="page-head"><div><p class="eyebrow">PROJECT Q&amp;A</p><h1>项目问答</h1><p>基于募集说明书和项目资料逐题回答，资料不足时明确列出补充要求。</p></div><a data-telemetry-id="project-qa-workspace.a-005" class="text-button" href="#qa">更换项目</a></header>${navigationProjectContext(location.hash)?.projectId===this.id?'':`<div class="pf-source-strip"><strong>${esc(this.project!.name)}</strong><a data-telemetry-id="project-qa-workspace.a-006" href="${esc(this.filesHref())}">项目文件 →</a></div>`}`;}


 private prospectusIssue(){
  const d=this.state!.draft,source=d.source??this.state!.runs.find(r=>r.run_id===d.preparation_id)?.manifest.source.asset;
  const sourceName=source&&(this.state!.materials.find(m=>key(m.asset)===key(source))?.filename??this.state!.runs.find(r=>key(r.manifest.source.asset)===key(source))?.manifest.source.filename);
  if(sourceName){const format=qaCoreDocumentIssue(sourceName,'source');if(format)return format;}
  if(this.prospectusPanel?.busy)return '募集说明书正在上传或保存，完成后可开始回答。';
  const issue=qaProspectusIssue(this.state!.prospectus,d.materials,source);
  return !source&&issue?issue.replace('问题清单已保留。',''):issue;
 }
 private defaultMaterials(r:QaRun){
  const items=this.state!.materials.filter(m=>key(m.asset)!==key(r.manifest.source.asset));
  const prospectus=this.state!.prospectus;
  if(prospectus)items.sort((a,b)=>Number(key(b.asset)===key(prospectus.asset))-Number(key(a.asset)===key(prospectus.asset)));
  return items.slice(0,50).map(m=>structuredClone(m.asset));
 }
 private selectProspectus(){
  if(this.locked()||this.busy||!this.state!.prospectus)return;
  const d=this.state!.draft,p=this.state!.prospectus;
  const format=qaCoreDocumentIssue(p.filename,'prospectus');if(format){this.status(format);return;}
  const source=d.source??this.state!.runs.find(r=>r.run_id===d.preparation_id)?.manifest.source.asset;
  if(source&&key(source)===key(p.asset)){this.status('问题清单不能作为募集说明书，请重新选择。');return;}
  if(!d.materials.some(a=>key(a)===key(p.asset))){
   if(d.materials.length>=50){this.status('本轮材料已达 50 份，请先移除一份补充材料，再选入募集说明书。');return;}
   d.materials=[structuredClone(p.asset),...d.materials];this.changed();
  }
  this.paint();
 }
 private workflow(run:QaRun|undefined){
  const active=run?.operation==='answer'?run.state==='succeeded'?2:1:0;
  return `<ol class="qa-workflow" aria-label="项目问答流程">${steps.map((label,i)=>`<li ${i===active?'aria-current="step"':''}><span>${i+1}</span>${label}</li>`).join('')}</ol>`;
 }
 private documentUploadCard(kind:'source'|'prospectus',filename:string|undefined,status:string,extra='',actions=''){
  const prospectus=kind==='prospectus',title=prospectus?'募集说明书':'问题清单',inputId=prospectus?'qa-prospectus-upload':'qa-upload',formatsId=prospectus?'qa-prospectus-formats':'qa-source-formats';
  const asset=prospectus?this.state!.prospectus?.asset:this.state!.draft.source;
  const material=asset?this.state!.materials.find(m=>key(m.asset)===key(asset)):undefined;
  return `<section class="panel qa-upload qa-input-card ${prospectus?'qa-project-materials':''}" aria-label="${prospectus?'项目资料':'问题清单上传'}"><div class="qa-input-heading"><div class="qa-upload-icon" aria-hidden="true">${prototypeIcon('file')}</div><div class="qa-upload-copy"><h2>${title}</h2><p>${prospectus?'作为本轮回答的必需资料，与问题清单和其他材料一起使用。':'上传需回答的问题清单，结合本项目材料逐题回答。'}</p></div></div><div class="qa-input-file ${prospectus?'qa-prospectus-row':''}">${filename?`<strong>${esc(filename)}</strong>`:'<span class="muted">尚未上传'+title+'</span>'}${status?`<p>${esc(status)}</p>`:''}${qaMaterialConversion(material)}</div>
   ${uploadPicker(`<input data-telemetry-id="project-qa-workspace.input-007" id="${inputId}" type="file" accept="${qaUploadAccept('source')}" aria-describedby="${formatsId}" aria-label="上传${title}" ${this.locked()||this.busy||this.hasUploads()?'disabled':''}>`,{label:(filename?'更换':'选择')+title})}
   <div class="qa-input-hints"><p>上传仅保存材料，点击“开始回答”后处理。</p><p id="${formatsId}">${qaUploadFormats('source')}</p><p>PDF 请先转换为 .docx，并核对文字、表格和排版。</p>${prospectus?'<div id="qa-prospectus-inline-upload"></div>':''}${extra}</div><footer class="qa-input-actions">${actions}</footer></section>`;
 }
 private projectMaterials(run?:QaRun){
  const historical=run?.operation==='answer',p=historical?run.manifest.prospectus:this.state!.prospectus;
  const selected=p&&(historical||this.state!.draft.materials.some(a=>key(a)===key(p.asset)));
  if(!historical)return this.documentUploadCard('prospectus',p?.filename,p?`采用版本 V${p.sequence} · ${selected?'已纳入本轮材料':'回答前需选入本轮材料'}`:'',this.prospectusSelectionIssue?`<p class="qa-warning" role="alert">${esc(this.prospectusSelectionIssue)}</p>`:'',`${p&&!run&&!selected?`<button data-telemetry-id="project-qa-workspace.button-008" class="btn secondary" id="qa-select-prospectus" ${this.locked()?'disabled':''}>用于本轮回答</button>`:''}<button data-telemetry-id="project-qa-workspace.button-009" class="text-button" id="qa-manage-prospectus" ${this.locked()||this.busy?'disabled':''}>${p?'管理已保存版本':'选择已保存版本'}</button><button data-telemetry-id="project-qa-workspace.button-010" class="text-button" id="qa-refresh-materials" ${this.locked()?'disabled':''}>刷新项目资料</button>${!p?'<span class="qa-material-badge is-missing" data-qa-prospectus-badge>缺少募集说明书</span>':''}`);
  return `<section class="panel qa-project-materials" aria-label="项目资料"><header><div><h2>本轮项目资料</h2><p>回答使用提交时固定的材料版本。</p></div><span class="qa-material-badge ${p?'':'is-missing'}">${p?'募集说明书已就绪':'历史依据待核对'}</span></header><div class="qa-prospectus-row"><span class="qa-upload-icon" aria-hidden="true">${prototypeIcon('file')}</span><div><strong>${p?esc(p.filename):'此历史任务未单独记录募集说明书版本'}</strong><p>${p?`采用版本 V${p.sequence} · 已纳入本轮材料`:'请在逐题回答中核对当时引用的材料。'}</p></div></div></section>`;
 }
 private async manageProspectus(file?:File){
  if(this.locked()||this.busy||this.hasUploads())return;
  if(this.prospectusPanel?.hasUnconfirmed){await this.prospectusPanel.beforeLeave();return;}
  this.prospectusPanel?.dispose();
  const d=file?undefined:this.modal('本项目募集说明书','<div id="qa-prospectus-panel"></div>');
  const host=file?document.querySelector<HTMLElement>('#qa-prospectus-inline-upload')!:d!.querySelector<HTMLElement>('#qa-prospectus-panel')!;
  if(file)host.innerHTML=uploadFileRowHtml({filename:file.name,metadata:'募集说明书',status:'正在准备文件…',progress:uploadActivity()});
  const panel=this.prospectusPanel=new ProspectusPanel(this.api,this.state!.prospectus?.project_id??this.id!,host,async()=>!this.busy&&!this.locked(),async()=>{
   const fresh=await this.read();if(!this.live())return;
   const previous=this.state!.prospectus;
   this.state!.prospectus=fresh.prospectus;this.state!.materials=fresh.materials;
   if(fresh.prospectus){
    const draft=this.state!.draft,next=structuredClone(fresh.prospectus.asset);
    const materials=draft.materials.filter(a=>key(a)!==key(next)&&(!previous||key(a)!==key(previous.asset)));
    if(materials.length<50){draft.materials=[next,...materials];this.changed();}
    else this.status('募集说明书已选用。本轮材料已达 50 份，请移除一份补充材料后选入募集说明书。');
   }
   if(d)d.close();else{panel.dispose();if(this.prospectusPanel===panel)this.prospectusPanel=undefined;}this.paint();
  },()=>this.syncActions(),'qa',this.owner);
  if(file)panel.setInlineUpload(file);
  const guard=(e:Event)=>{if(panel.hasUnconfirmed){e.preventDefault();e.stopImmediatePropagation();void panel.beforeLeave();}};
  d?.querySelector('[data-close]')!.addEventListener('click',guard,true);d?.addEventListener('cancel',guard,true);
  d?.addEventListener('close',()=>{panel.dispose();if(this.prospectusPanel===panel)this.prospectusPanel=undefined;});
  try{await panel.refresh();if(file&&this.live()&&host.isConnected)panel.selectUploadFile(file);}catch(e){if(host.isConnected)host.innerHTML='<p role="alert">'+esc(this.error(e,'read'))+'</p>';}finally{this.syncActions();}
 }
 private preparationResult(r:QaRun){
  const questions=r.result?.questions??[];
  return `<div class="qa-prepared"><div class="qa-prepared-heading"><span class="qa-material-badge ${questions.length?'':'is-missing'}">${questions.length?'问题清单已就绪':'需要重新上传'}</span><h3>${questions.length?`问题清单 · ${questions.length} 题`:'暂未能整理出可回答的问题'}</h3><p>${questions.length?'这是另一份历史问题清单，可用于新一轮回答。':'请检查问题清单正文，或更换可读取的 Word（.docx） 后重试。'}</p></div>${questions.length?`<ol class="qa-candidate-list">${questions.map(q=>`<li><p>${esc(q.question)}</p><small>原文段落 ${q.start+1}${q.end>q.start?'–'+(q.end+1):''}</small></li>`).join('')}</ol>`:''}${r.result?.warnings.map(w=>`<p class="qa-warning">${esc(preparationWarning(w))}</p>`).join('')??''}<footer class="qa-actions"><p>尚未开始回答</p><button data-telemetry-id="project-qa-workspace.button-011" class="btn primary" id="qa-use-preparation" ${this.locked()||!r.result?'disabled':''}>将此清单用于新一轮</button></footer></div>`;
 }
 private preparationStatus(r:QaRun){
  if(r.state==='succeeded')return `<section class="qa-preparation-status" aria-label="问题清单识别结果">${this.preparationResult(r)}</section>`;
  const active=!terminal.has(r.state);
  return `<section class="qa-preparation-status" aria-label="问题清单识别状态"><h3>理解问题清单 · ${esc(runStateLabel[r.state as keyof typeof runStateLabel]??r.state)}</h3><p>${active?`${['paused','awaiting_input'].includes(r.state)?'识别已暂停。':'正在识别原文件中的问题，供您确认选题。'}尚未开始回答，也没有生成可下载的回答文档。`:'本次未能完成问题识别。请检查文件后重新上传；尚未开始回答。'}</p>${active?`<p>原文件已保留；识别运行时关闭页面也会继续。</p>${['paused','awaiting_input'].includes(r.state)?`<button data-telemetry-id="project-qa-workspace.button-012" class="btn secondary" data-run-action="resume" ${this.pending?'disabled':''}>继续识别</button>`:''}<button data-telemetry-id="project-qa-workspace.button-013" class="text-button" data-run-action="cancel" ${this.pending?'disabled':''}>停止识别</button>`:''}</section>`;
 }
 private answerActivity(r:QaRun){
  switch(r.state){
   case 'paused':return '回答已暂停，尚未生成可下载文档。';
   case 'awaiting_input':return '等待补充材料，尚未生成可下载文档。';
   case 'preparing':case 'queued':return '回答任务已提交，等待开始。';
   case 'validating':return '正在检查回答与问题清单的对应关系。';
   case 'delivering':return '正在把回答写回问题清单并生成 Word。';
   case 'settlement_pending':return '正在确认 Word 交付结果。';
   default:return r.manifest.price_version===PROJECT_QA_LIST_PRICE.version?'正在识别并回答整份问题清单；写回原文档后提供 Word 下载。':'正在逐题回答；写回问题清单后提供 Word 下载。';
  }
 }
 private usePreparation(r:QaRun){
  if(this.locked()||!r.result)return;
  const draft:QaDraft={preparation_id:r.run_id,questions:structuredClone(r.result.questions),materials:this.defaultMaterials(r),requirements:'',use_knowledge:false};
  const check=qaPreparationFor(draft,this.state!.runs,this.id!);if(check.error){this.status(check.error);return;}
  this.state!.draft=draft;this.needsKnowledgeChoice=false;this.sourceRun=r.run_id;this.dirty=true;this.persist();
 }
 private prepareCurrentRun(){
  const run=this.currentRun();
  if(!run||run.operation!=='prepare'||run.state!=='succeeded'||this.locked()||this.state!.draft.preparation_id===run.run_id)return;
  // Only a newly requested preparation, or an empty workspace, adopts itself.
  // Merely visiting an older run must not replace another round's edits.
  if(this.sourceRun===run.run_id||(!this.state!.draft.preparation_id&&!this.dirty))this.usePreparation(run);
 }
 private activeTasks(){
  const active=this.state!.runs.filter(run=>!terminal.has(run.state)&&run.run_id!==this.selectedRun());
  if(!active.length)return '';
  return `<section class="qa-recovery" aria-label="进行中的项目问答"><h2>进行中的项目问答</h2>${active.map(run=>`<p>${run.operation==='prepare'?'理解问题清单（尚未开始回答）':'回答问题并写回文档'} · ${esc(runStateLabel[run.state as keyof typeof runStateLabel]??'状态待核对')}</p><a data-telemetry-id="project-qa-workspace.a-014" class="btn secondary" href="${esc(this.href({run:run.run_id}))}">查看${run.operation==='prepare'?'识别状态':'回答进度与操作'}</a>`).join('')}</section>`;
 }

 private scanJournal(){
  const read=this.journal!.readAll();
  if(read.status!=='valid'){this.cacheError(read.status);return;}
  const own=this.pending?this.snapshot():undefined;
  if(own){
   const retained=this.journal!.retain(own);
   if(retained.status!=='valid'){this.cacheError(retained.status);return;}
  }
  this.journalChoices=read.values.filter(value=>!own||JSON.stringify(value)!==JSON.stringify(own));
 }
 private chooseJournal(index:number){
  const value=this.journalChoices[index];if(!value||this.pending)return;
  const read=this.journal!.readAll();
  if(read.status!=='valid'||!read.values.some(item=>JSON.stringify(item)===JSON.stringify(value))){this.cacheError(read.status);this.paint();return;}
  const parent=this.cache!.read();
  if(parent.status!=='valid'&&parent.status!=='empty'){this.cacheError(parent.status);this.paint();return;}
  this.adoptLocal(value);this.detachedPending=true;this.journalChoices=[];this.cacheProblem='';
  if(parent.status==='empty'){const restored=this.cache!.save(value,null);if(restored.status!=='valid'){this.cacheError(restored.status);this.paint();return;}this.cached=restored.value;}
  else this.cached=parent.value!;
  this.message='已恢复独立保存的原请求。尚未重新提交，请核对原范围与费用后明确恢复。';this.paint();
 }
 private finishRecovery(previous:QaRecoveryValue,next:QaRecoveryValue):{ok:boolean;foreign:boolean}{
  const stored=this.cache!.read();let foreign=false;
  if(stored.status!=='valid'&&stored.status!=='empty'){this.cacheError(stored.status);return {ok:false,foreign:false};}
  const matches=stored.status==='valid'&&JSON.stringify(stored.value)===JSON.stringify(previous);
  if(!this.detachedPending||matches){
   const saved=this.cache!.save(next,this.detachedPending?stored.status==='valid'?stored.value:null:this.cached);
   if(saved.status!=='valid'){this.detachedPending=true;this.cacheError(saved.status);return {ok:false,foreign:false};}
   this.cached=saved.value;
  }else{
   // Another page owns this draft slot. Only our independent original envelope
   // may be confirmed; its acknowledgement never replaces the other preparation.
   this.cached=stored.status==='valid'?stored.value:null;foreign=true;
  }
  const confirmed=this.journal!.confirm(previous);
  if(confirmed.status!=='empty'){
   // The API receipt (or exact draft GET) is already authoritative and the
   // main draft is safe. A delete/readback failure is local cleanup uncertainty,
   // not an unknown server request. Keep its exact task navigation available.
   this.detachedPending=false;this.cacheProblem='';this.message='服务器已确认本次请求。本机恢复记录清理尚待核对。';return {ok:true,foreign};
  }
  this.detachedPending=false;this.cacheProblem='';return {ok:true,foreign};
 }
 private async retryOriginalConflict(){
  if(!this.pending)return;
  const read=this.cache!.read();
  if(read.status!=='valid'&&read.status!=='empty'){this.cacheError(read.status);this.paint();return;}
  const retained=this.journal!.retain(this.snapshot());
  if(retained.status!=='valid'){this.cacheError(retained.status);this.paint();return;}
  this.detachedPending=true;this.cacheProblem='';
  if(this.pending.kind==='draft')await this.refreshPendingDraft();else await this.sendPending();
 }
 private draftSummary(draft:QaDraft,label:string,context:unknown){
  return '<h3>'+esc(label)+'</h3><p>'+draft.questions.length+' 题 · '+draft.materials.length+' 份材料</p><p>'+esc(draft.requirements)+'</p><ul>'+draft.questions.map(q=>'<li>原文段落 '+(q.start+1)+'：'+esc(q.question)+'</li>').join('')+'</ul>'+qaReferenceSummary(draft.materials,this.state!.materials,this.references.reviewScope([this.id,label,draft,context]));
 }
 private recheckCache(){
  const stored=this.cache!.read();
  if(stored.status==='valid'&&JSON.stringify(stored.value)!==JSON.stringify(this.cached)){
   this.foreign=stored.value;this.cacheProblem='本机已有另一页面保存的恢复记录。两份内容已列出，请核对后明确选择；不会覆盖另一页面的原请求。';this.paint();return;
  }
  if(stored.status==='invalid'||stored.status==='unavailable'){this.cacheError(stored.status);this.paint();return;}
  if(stored.status==='empty'&&this.cached!==null){this.cacheProblem='本机恢复记录已被其他页面移除。当前输入仍保留，请先复制内容并核对其他页面。';this.paint();return;}
  this.persist();this.paint();
 }
 private useStored(){
  if(this.pending){this.status('本页原请求尚未核实，不能用另一份准备替换。');return;}
  const stored=this.cache!.read();
  if(stored.status!=='valid'||JSON.stringify(stored.value)!==JSON.stringify(this.foreign)){this.recheckCache();return;}
  this.cached=stored.value;this.adoptLocal(stored.value);this.foreign=undefined;this.cacheProblem='';
  this.conflict=!this.pending&&stored.value.revision!==this.server!.revision;
  this.message='已采用所选本机恢复记录。尚未提交新请求。';this.paint();
 }
 private recovery(){
  if(!this.pending&&this.journalChoices.length)return `<section class="qa-recovery"><h2>发现独立保存的原请求</h2><p>另一页面的准备记录没有覆盖这些原请求。重新打开页面不会自动提交，请先选择要核对的一项。</p>${this.journalChoices.map((value,index)=>`<article><h3>${{draft:'准备内容保存',prepare:'问题清单整理',answer:'回答任务'}[value.pending!.kind]}</h3><p>原修订 ${value.revision} · ${value.draft.questions.length} 题 · ${this.pendingPrice(value.pending)}</p>${this.references.reviewDetails(['journal',this.id,value],'原问题、材料和要求',this.draftSummary(value.draft,'原请求准备',value))}<button data-telemetry-id="project-qa-workspace.button-015" class="btn secondary" ${index===0?'id="qa-restore-journal"':''} data-qa-journal="${index}">采用此原请求，继续核对</button></article>`).join('')}</section>`;

  if(this.cacheProblem)return `<section class="qa-recovery"><h2>请先恢复本机保存</h2><p>${esc(this.cacheProblem)}</p><p>${this.pending?'原'+({draft:'保存',prepare:'问题整理',answer:'回答'}[this.pending.kind])+'请求仍保留，当前不会重新提交。':''}</p>${this.foreign?`${this.references.reviewDetails(['stored',this.id,this.state!.revision,this.state!.draft,this.pending,this.foreign],'对照当前页面与已有恢复记录',this.draftSummary(this.state!.draft,'当前页面准备',[this.state!.revision,this.pending])+this.draftSummary(this.foreign.draft,'已有恢复记录',this.foreign)+'<p>已有记录'+(this.foreign.pending?'包含待核实的原请求':'尚未提交新任务')+'。采用会替换当前页准备，可先复制上方内容。</p>',true)}<button data-telemetry-id="project-qa-workspace.button-016" class="btn secondary" id="qa-use-stored" ${this.pending?'disabled':''}>采用已有恢复记录</button>`:''}${this.pending?`<p>原请求仍按 ${this.state!.draft.questions.length} 题、${this.pendingPrice(this.pending)} 核对；尚未受理时会首次提交原请求。不会改写另一页面准备。</p><button data-telemetry-id="project-qa-workspace.button-017" class="btn secondary" id="qa-retry-original-conflict">${this.pending.kind==='draft'?'只读核对本页原保存':'恢复或提交本页原请求'}</button>`:''}<button data-telemetry-id="project-qa-workspace.button-018" class="btn secondary" id="qa-recheck-cache">重新读取恢复记录</button></section>`;

  if(this.pending){
   const kind=this.pending.kind,points=BigInt(this.state!.draft.questions.length)*int64(this.unitPoints);
   return `<section class="qa-recovery" role="region" aria-label="恢复原请求"><h2>${kind==='draft'?'准备内容保存结果待核实':kind==='prepare'?'问题清单处理请求待核实':'回答请求待核实'}</h2>${this.references.reviewDetails(['pending',this.id,this.state!.revision,this.state!.draft,this.pending],'核对原问题、材料和要求',this.draftSummary(this.state!.draft,'原请求准备',[this.state!.revision,this.pending]))}<p>${kind==='draft'?'原问题、材料和要求已保留。只读取服务器版本，完整一致后才解除冻结；不会再次保存。':kind==='prepare'?'原问题清单和请求已保留。重新打开页面不会自动提交。':'原 '+this.state!.draft.questions.length+' 题、'+this.state!.draft.materials.length+' 份材料和 '+this.pendingPrice(this.pending)+' 费用确认已保留。重新打开页面不会自动提交。'}</p><p>${kind==='draft'?'如果服务器已有其他修改，将保留双方内容，不覆盖最新版本。':kind==='answer'?'“恢复或提交原请求”会查询原提交回执；若原请求未被接收，会首次开始原任务并预留上述费用。':'“恢复或提交原请求”会恢复原回执；若原请求未被接收，会首次开始问题整理。'}</p>${kind==='draft'?'<button data-telemetry-id="project-qa-workspace.button-019" class="btn secondary" id="qa-refresh-pending">只读核对保存结果</button>':'<button data-telemetry-id="project-qa-workspace.button-020" class="btn secondary" id="qa-retry-pending">恢复或提交原请求</button>'}</section>`;
  }
  if(this.conflict&&this.server)return `<section class="qa-recovery"><h2>选择要继续的准备内容</h2><p>本机：${this.state!.draft.questions.length} 题，${this.state!.draft.materials.length} 份材料，修订 ${this.state!.revision}。服务器：${this.server.draft.questions.length} 题，${this.server.draft.materials.length} 份材料，修订 ${this.server.revision}。</p>${this.references.reviewDetails(['conflict',this.id,this.state!.revision,this.state!.draft,this.server.revision,this.server.draft],'对照两份回答要求、问题与材料',this.draftSummary(this.state!.draft,'本机准备',this.state!.revision)+this.draftSummary(this.server.draft,'服务器准备',this.server.revision))}<p>选择仅更新本机准备。之后仍需确认保存和费用，才会开始回答。</p><button data-telemetry-id="project-qa-workspace.button-021" class="btn secondary" id="qa-keep-local">保留本机准备，在最新修订上继续</button><button data-telemetry-id="project-qa-workspace.button-022" class="text-button" id="qa-use-server">使用服务器准备</button></section>`;
  if(this.cacheProblem)return `<section class="qa-recovery"><h2>请先恢复本机保存</h2><p>${esc(this.cacheProblem)}</p><button data-telemetry-id="project-qa-workspace.button-023" class="btn secondary" id="qa-recheck-cache">重新读取恢复记录</button></section>`;
  return '';
 }
 private paint(){
  bindUploadPickers(document);
  if(!this.live()||!this.state)return;
  clearTimeout(this.timer);
  this.references.capture();
  const preview=document.querySelector<HTMLDetailsElement>('[data-qa-questions-preview]');if(preview)this.questionsOpen=preview.open;
  document.querySelectorAll<HTMLDetailsElement>('[data-qa-answer-run][data-qa-answer-question]').forEach(row=>{
   const run=row.dataset.qaAnswerRun!,question=row.dataset.qaAnswerQuestion!;let saved=this.answerDisclosures.get(run);if(!saved){saved=new Map();this.answerDisclosures.set(run,saved);}saved.set(question,row.open);
  });
  const run=this.currentRun(),requested=this.selectedRun(),check=qaPreparationFor(this.state.draft,this.state.runs,this.id!),prepared=check.preparation,locked=this.locked()||this.busy;
  const editing=(!requested&&!this.state.draft.preparation_id)||(prepared&&(this.pending||!requested||run?.run_id===prepared.run_id));
  const preparing=run?.operation==='prepare'&&!editing;
  let content=editing?'':requested&&!run?`<div class="collection-empty"><h3>无法读取指定的问答版本</h3><p>此版本可能已移除或暂不可用。没有改用其他版本。</p><a data-telemetry-id="project-qa-workspace.a-024" href="${esc(this.href())}">返回本项目准备内容与历史</a></div>`:preparing?'<p class="muted">这是旧版任务的问题识别记录。新版清单从“开始回答”后识别并回填。</p>':run?this.result(run):`<div class="collection-empty"><h3>让回答留在问题旁边</h3><p>上传问题清单和项目材料 → 开始回答 → 下载已回填的 Word</p>${this.state.draft.preparation_id?`<p role="alert">${esc(check.error??'当前准备依据无法核实，请重新读取。')} 现有输入仍保留。</p>`:''}</div>`;
  if(!editing&&(run||!prepared)&&this.uploadEnvelopes.some(e=>e.kind==='supplement'))content+=`<details class="qa-materials" open><summary data-telemetry-id="project-qa-workspace.summary-025">原准备的补充材料</summary>${'<p class="muted" id="qa-supplement-formats">'+qaUploadFormats('supplement')+'</p>'+this.uploadRows('supplement')}</details>`;
  const empty=!run&&!requested&&!prepared&&!this.state.draft.source;
  const history=this.state.runs.filter(r=>r.operation==='answer').sort((a,b)=>b.sequence-a.sequence);
  const sourceName=run?.manifest.source.filename??prepared?.manifest.source.filename??this.state.materials.find(m=>this.state!.draft.source&&key(m.asset)===key(this.state!.draft.source))?.filename;
  const upload=editing?this.documentUploadCard('source',sourceName,sourceName?'问题清单已保存':'',this.uploadRows('source')):`<section class="panel qa-upload ${empty?'qa-upload-empty':'qa-upload-compact'}" aria-label="问题清单上传">
   <div class="qa-upload-icon" aria-hidden="true">${prototypeIcon('file')}</div><div class="qa-upload-copy"><h2>${empty?'上传问题清单':'问题清单'}</h2><p>${sourceName?esc(sourceName):'选择 Word 或 PDF，结合本项目材料逐题回答。'}</p></div>
   ${uploadPicker(`<input data-telemetry-id="project-qa-workspace.input-026" id="qa-upload" type="file" accept="${qaUploadAccept('source')}" aria-describedby="qa-source-formats" aria-label="上传问题清单" ${locked||this.hasUploads()?'disabled':''}>`,{label:empty?'选择问题清单':'更换问题清单'})}
   ${empty?`<small>上传仅保存材料，点击“开始回答”后处理。</small>`:''}
   <p class="muted" id="qa-source-formats">${qaUploadFormats('source')}</p>${this.uploadRows('source')}
   ${preparing?this.preparationStatus(run!):''}
   ${empty?'<p class="qa-format-note">PDF 请先转换为 .docx，并核对文字、表格和排版。</p>':''}
  </section>`;
  const resultFirst=run?.operation==='answer'&&!editing;
  const supporting=upload+this.projectMaterials(run);
  if(editing)content=this.draft(prepared,'<div class="qa-input-documents">'+supporting+'</div>');
  const documentPanel=`<section class="panel qa-document"><h2>${editing?'准备材料与回答要求':preparing?'旧版问题识别':run?.operation==='answer'&&!terminal.has(run.state)?'回答进度':'回答成果'}</h2>${resultFirst?`<p class="qa-result-context ${run!.manifest.prospectus?'':'qa-warning'}">${run!.manifest.prospectus?'本轮依据：'+esc(run!.manifest.prospectus.filename)+' · V'+run!.manifest.prospectus.sequence:'此历史任务未单独记录募集说明书版本，请核对逐题引用。'}</p>`:''}<div id="qa-document-body">${content}</div></section>`;
  this.shell(`<div class="qa-page" data-view="${resultFirst?'result':'preparation'}">${this.header()}<p id="project-qa-status" role="status">${esc(this.statusText())}</p>${this.preparingUpload?uploadProgressHtml(uploadActivity(),this.preparingUpload.name):''}${this.recovery()}${this.activeTasks()}
   <div class="qa-toolbar" ${!history.length?'hidden':''}><label for="qa-history">历史记录</label><select data-telemetry-id="project-qa-workspace.select-027" id="qa-history" aria-label="问答历史版本" ${locked?'disabled':''}><option value="">准备下一轮</option>${history.map(r=>`<option value="${esc(r.run_id)}" ${r.run_id===run?.run_id?'selected':''}>${r.answer_sequence?`第 ${r.answer_sequence} 次 · `:''}回答问题 · ${esc(runStateLabel[r.state as keyof typeof runStateLabel]??'状态待核对')} · ${esc(date(r.created_at))}</option>`).join('')}</select></div>
   ${this.workflow(run)}<div class="qa-layout">${editing?documentPanel:resultFirst?documentPanel+supporting:supporting+documentPanel}</div></div>`,'qa');
  document.querySelector('#qa-manage-prospectus')?.addEventListener('click',()=>void this.manageProspectus());
  document.querySelector<HTMLInputElement>('#qa-prospectus-upload')?.addEventListener('change',e=>{
   const input=e.target as HTMLInputElement,file=input.files?.[0];input.value='';if(!file)return;
   this.prospectusSelectionIssue=qaUploadIssue(file,'source').replaceAll('问题清单','募集说明书');
   if(this.prospectusSelectionIssue){this.paint();return;}void this.manageProspectus(file);
  });
  document.querySelector('#qa-select-prospectus')?.addEventListener('click',()=>this.selectProspectus());
  document.querySelector('#qa-refresh-materials')?.addEventListener('click',()=>void this.act(async()=>{const fresh=await this.read();if(!this.live())return;this.state!.prospectus=fresh.prospectus;this.state!.materials=fresh.materials;this.paint();},'read'));
  document.querySelector<HTMLInputElement>('#qa-upload')!.addEventListener('change',e=>{
   const file=(e.target as HTMLInputElement).files?.[0];
   if(file)void this.act(()=>this.startUploads([file],'source'),'save');
  });
  document.querySelector('#qa-history')!.addEventListener('change',e=>{if(!this.locked())location.hash=this.href((e.target as HTMLSelectElement).value?{run:(e.target as HTMLSelectElement).value}:{});});
  document.querySelector('#qa-retry-pending')?.addEventListener('click',()=>void this.act(()=>this.sendPending(),this.pending?.kind==='draft'?'save':'submit'));
  document.querySelector('#qa-refresh-pending')?.addEventListener('click',()=>void this.act(()=>this.refreshPendingDraft(),'read'));
  document.querySelector('#qa-keep-local')?.addEventListener('click',()=>this.resolveConflict(false));
  document.querySelector('#qa-use-server')?.addEventListener('click',()=>this.resolveConflict(true));
  document.querySelector('#qa-recheck-cache')?.addEventListener('click',()=>this.recheckCache());
  document.querySelector('#qa-use-stored')?.addEventListener('click',()=>this.useStored());
  document.querySelector('#qa-retry-original-conflict')?.addEventListener('click',()=>void this.act(()=>this.retryOriginalConflict(),this.pending?.kind==='draft'?'read':'submit'));
  document.querySelectorAll<HTMLElement>('[data-qa-journal]').forEach(button=>button.addEventListener('click',()=>this.chooseJournal(Number(button.dataset.qaJournal))));
  if(editing)this.bindDraft(prepared);else if(run)this.bindResult(run);
  this.bindUploads();this.syncActions();this.references.bind();
  if(this.state.runs.some(r=>!terminal.has(r.state)))this.poll();
 }
 private resolveConflict(useServer:boolean){
  if(this.pending||!this.server)return;
  if(useServer){this.state!.draft=structuredClone(this.server.draft);this.needsKnowledgeChoice=false;this.sourceRun=undefined;this.dirty=false;}
  else this.dirty=true;
  this.state!.revision=this.server.revision;
  if(this.persist()){this.conflict=false;this.message=useServer?'已采用服务器准备；尚未开始回答。':'本机准备已放在最新修订上，请核对后保存；尚未覆盖服务器。';}
  this.paint();
 }
 private draft(prepared?:QaRun,uploads=''){
  if(!this.state!.draft.preparation_id)return this.directDraft(uploads);
  if(!prepared)return '<p class="qa-warning">旧版问题清单解析结果不可用，请重新读取。</p>';
  const d=this.state!.draft,points=BigInt(d.questions.length)*int64(this.unitPoints),pendingQuote=isCnyPrice(this.state!.price);
  const available=this.state!.materials.filter(m=>key(m.asset)!==key(prepared.manifest.source.asset));
  const missing=d.materials.filter(a=>!available.some(m=>key(a)===key(m.asset)));
  return `<p class="qa-round-summary">本轮 <strong>${d.questions.length} 个问题</strong> ${pendingQuote?' · 本次费用依问题与材料范围报价':`· 每题 ${this.priceText(this.unitPoints)} · 本轮 <strong>${this.priceText(points)}</strong>`}</p>${this.sourceRun&&this.state!.runs.find(r=>r.run_id===this.sourceRun)?.operation==='answer'?'<p class="qa-warning">已从指定历史任务准备下一轮，尚未提交。可补充材料和回答要求。</p>':''}<p id="qa-word-scope" class="muted">${wordScope}</p>${this.prospectusIssue()?`<p class="qa-warning" id="qa-required-material">${esc(this.prospectusIssue()!)}</p>`:''}<fieldset id="qa-preparation-controls" ${this.locked()||this.busy?'disabled':''}><legend class="sr-only">本轮准备内容</legend>${uploads}${prepared.result!.warnings.map(w=>`<p class="qa-warning">${esc(preparationWarning(w))}</p>`).join('')}<details class="qa-question-preview" data-qa-questions-preview ${this.questionsOpen||!d.questions.length?'open':''}><summary data-telemetry-id="project-qa-workspace.summary-028">查看问题内容 · ${d.questions.length} 题</summary><div class="qa-question-list">${d.questions.map((q,i)=>`<article data-qa-question-id="${q.id}"><div><strong>问题 ${i+1}</strong></div><p>${esc(q.question)}</p></article>`).join('')||'<div class="qa-prepared-heading"><h3>暂未能整理出可回答的问题</h3><p>请检查问题清单正文，或更换可读取的 Word（.docx） 后重试。</p></div>'}</div></details>${this.references.render(JSON.stringify([this.id,d.preparation_id]),available,d.materials,this.supplementUpload())}<label class="qa-field">本轮回答要求（选填）<textarea data-telemetry-id="project-qa-workspace.textarea-029" id="qa-requirements" ${d.included_followup_of?'readonly':''} rows="3" maxlength="16000" placeholder="例如：逐项解释报告期变化，保留待补材料提示">${esc(d.requirements)}</textarea></label>${d.included_followup_of?'<section class="qa-warning"><p>本轮沿用原题与原要求，按原单核实补料／修正，不新增收费。</p><button data-telemetry-id="project-qa-workspace.button-030" class="text-button" id="qa-new-scope">改为新事实／独立范围，重新报价</button></section>':''}<section class="qa-start-summary" aria-label="本轮费用"><h3>${pendingQuote?'本轮任务范围':'本轮费用 · '+this.priceText(points)}</h3>${this.state!.prospectus?`<p>本轮使用：${esc(this.state!.prospectus.filename)} · V${this.state!.prospectus.sequence}，以及 ${Math.max(0,d.materials.length-1)} 份补充材料。</p>`:''}<p>${pendingQuote?'按本轮实际范围计费；原范围内补料与平台纠错包含。':'开始时冻结积分，回答文档交付后扣费；包含待补材料建议。失败或取消释放冻结积分，补充材料后重新回答按新一轮所选问题数计费。'}</p></section><footer class="qa-actions"><button data-telemetry-id="project-qa-workspace.button-031" class="btn secondary" id="qa-save">保存准备内容</button><button data-telemetry-id="project-qa-workspace.button-032" class="btn primary" id="qa-start" ${!d.questions.length||missing.length||this.prospectusIssue()?'disabled':''}>${pendingQuote?'开始回答':'开始回答 · '+this.priceText(points)}</button></footer></fieldset>`;
 }
 private supplementUpload(){
  return '<h3>其他项目材料（选填）</h3><p class="muted">财务报告、业务明细等可在这里上传；上传后自动选入本轮回答。</p>'+uploadPicker('<input data-telemetry-id="project-qa-workspace.input-033" id="qa-supplement" type="file" accept="'+qaUploadAccept('supplement')+'" aria-describedby="qa-supplement-formats" multiple aria-label="补充项目材料" '+(this.hasUploads()?'disabled':'')+'>',{label:'补充项目材料'})+'<p class="muted" id="qa-supplement-formats">'+qaUploadFormats('supplement')+'</p>'+this.uploadRows('supplement');
 }
 private directDraft(uploads=''){
  const d=this.state!.draft,source=d.source,available=this.state!.materials.filter(m=>!source||key(m.asset)!==key(source));
  const missing=d.materials.filter(a=>!available.some(m=>key(a)===key(m.asset))),prospectus=this.state!.prospectus;
  const selectedProspectus=prospectus&&d.materials.some(a=>key(a)===key(prospectus.asset));
  return `<p class="qa-round-summary">上传问题清单、募集说明书和其他项目材料，补齐后点击“开始回答”。</p><p id="qa-word-scope" class="muted">开始后识别全部问题、逐题回答，并将回答写回 Word。</p><fieldset id="qa-preparation-controls" ${this.locked()||this.busy?'disabled':''}><legend class="sr-only">回答材料与要求</legend>${uploads}${this.references.render(JSON.stringify([this.id,source]),available,d.materials,this.supplementUpload())}<label class="qa-field">本轮回答要求（选填）<textarea data-telemetry-id="project-qa-workspace.textarea-034" id="qa-requirements" rows="3" maxlength="16000" placeholder="例如：逐项解释报告期变化，保留待补材料提示">${esc(d.requirements)}</textarea></label>${this.prospectusIssue()?`<p class="qa-warning" id="qa-required-material">${esc(this.prospectusIssue()!)}</p>`:''}<section class="qa-start-summary" aria-label="开始前核对"><h3>开始前核对</h3>${selectedProspectus?`<p>本轮使用：${esc(prospectus.filename)} · V${prospectus.sequence}，以及 ${d.materials.length-1} 份补充材料。</p>`:`<p>已选 ${d.materials.length} 份项目材料；开始前请选入本项目募集说明书。</p>`}<p>开始时预留积分；回答文档交付后结算。任务失败或取消则释放预留积分。</p></section><footer class="qa-actions"><button data-telemetry-id="project-qa-workspace.button-035" class="btn secondary" id="qa-save">保存准备内容</button><button data-telemetry-id="project-qa-workspace.button-036" class="btn primary" id="qa-start" ${!source||missing.length||this.prospectusIssue()?'disabled':''}>开始回答</button></footer></fieldset>`;
 }
 private bindDraft(prepared?:QaRun){
  const d=this.state!.draft;
  const source=d.source??prepared?.manifest.source.asset;
  const materialPool=[...this.state!.materials.map(m=>m.asset),...d.materials];
  document.querySelectorAll<HTMLInputElement>('[data-qa-material]').forEach(c=>c.addEventListener('change',()=>{
   if(!c.isConnected)return;
   const selected=d.materials.some(a=>key(a)===c.dataset.materialKey);
   if(this.locked()){c.checked=selected;return;}
   if(c.checked){
    if(selected)return;
    const asset=materialPool.find(a=>key(a)===c.dataset.materialKey);
    if(!asset||c.dataset.qaMaterial==='missing'||source&&key(asset)===key(source)){c.checked=false;this.status('当前参考版本暂不可核实，原选择仍保留。');return;}
    if(d.materials.length>=50){c.checked=false;this.status('每轮最多参考 50 份材料，请先取消一份再添加。原选择已保留。');return;}
    d.materials=[...d.materials,structuredClone(asset)];
   }else d.materials=d.materials.filter(a=>key(a)!==c.dataset.materialKey);
   this.changed();this.paint();
  }));
  document.querySelector('#qa-requirements')!.addEventListener('input',e=>{if(!this.locked()){d.requirements=(e.target as HTMLTextAreaElement).value;this.changed();}});
  document.querySelector('#qa-new-scope')?.addEventListener('click',()=>{if(this.locked())return;delete d.included_followup_of;this.changed();void this.act(async()=>{await this.save();this.paint();},'save');});
  document.querySelector('#qa-save')!.addEventListener('click',()=>void this.act(async()=>{await this.save();this.status('本轮问题、材料与要求已保存。');},'save'));
  document.querySelector('#qa-start')!.addEventListener('click',()=>void this.act(()=>this.startAnswer(),'submit'));
  document.querySelector('#qa-supplement')!.addEventListener('change',e=>{
   const files=[...((e.target as HTMLInputElement).files??[])];
   if(!files.length)return;
   void this.act(async()=>{
    await this.startUploads(files,'supplement');
   },'save');
  });
 }
 private async save(){
  if(this.hasUploads())throw new UserFacingError('请先确认原上传或停止本机后续保存，再保存准备内容。');
  if(this.pending)throw new UserFacingError('请先核对原保存或提交请求。');
  if(this.conflict||this.cacheProblem)throw new UserFacingError('请先核对恢复记录。');
  if(this.state!.draft.preparation_id){
   const check=qaPreparationFor(this.state!.draft,this.state!.runs,this.id!);
   if(check.error)throw new UserFacingError(check.error);
  }
  if(!this.dirty){if(!this.persist())throw new UserFacingError(this.cacheProblem);return;}
  this.pending={kind:'draft',request:{expected_revision:this.state!.revision,draft:structuredClone(this.state!.draft)}};
  if(!this.persist()){this.paint();throw new UserFacingError(this.cacheProblem);}
  await this.sendPending();
 }

 private completeDraft(saved:QaWorkspace){
  const previous=this.snapshot(),next:QaRecoveryValue={revision:saved.revision,draft:structuredClone(saved.draft)};
  const finish=this.finishRecovery(previous,next);if(!finish.ok)return false;
  this.server=structuredClone(saved);this.state=structuredClone(saved);this.pending=undefined;this.sourceRun=undefined;this.dirty=false;this.needsKnowledgeChoice=false;
  if(finish.foreign){this.restore(saved);this.scanJournal();}
  return true;
 }
 private async refreshPendingDraft(){
  if(this.pending?.kind!=='draft')return;
  const pending=this.pending,fresh=await this.read();if(!this.live())return;this.server=structuredClone(fresh);
  this.state!.runs=fresh.runs;this.state!.materials=fresh.materials;this.state!.prospectus=fresh.prospectus;
  if(fresh.revision===pending.request.expected_revision+1&&qaSameDraft(fresh.draft,pending.request.draft)){
   if(this.completeDraft(fresh))this.message='已核对服务器：原准备内容已完整保存。';
  }else this.message='尚无法确认原保存。服务器修订或完整内容不一致，原请求与双方内容继续保留；不会覆盖服务器或再次保存。';
  this.paint();
 }
 private async sendPending(){
  const pending=this.pending;if(!pending||!this.verifyCache())return;
  try{
   if(pending.kind==='draft'){
    const saved=await this.request<QaWorkspace>('POST','/draft',pending.request);
    if(!Value.Check(QaWorkspaceSchema,saved)||saved.revision!==pending.request.expected_revision+1||!qaSameDraft(saved.draft,pending.request.draft))throw new ApiError(0,'DATA_UNAVAILABLE');
    if(!this.live())return;
    if(!this.completeDraft(saved))throw new UserFacingError(this.cacheProblem);
    this.message='本轮问题、材料与要求已保存。';this.paint();return;
   }
   const ack=await this.request<Dto<'QaRunResponse'>>('POST',pending.kind==='prepare'?'/prepare':'/runs',pending.request,pending.kind==='answer'?billingRecoveryHeaders('QaAnswerRequest',pending.request):{});
   if(!Value.Check(qaSchemas.QaRunResponse,ack))throw new ApiError(0,'DATA_UNAVAILABLE');
   if(!this.live())return;
   const previous=this.snapshot(),{pending:removed,...next}=previous;
   if(pending.kind==='prepare')next.sourceRun=ack.run_id;
   const finish=this.finishRecovery(previous,next);
   if(!finish.ok){this.paint();return;}
   this.pending=undefined;this.sourceRun=next.sourceRun;this.dirty=false;this.dialog?.close();
   location.hash=this.href({run:ack.run_id});
  }catch(error){
   if(!this.live())throw error;
   if(error instanceof ApiError&&error.status>=400&&error.status<500&&noAcceptance.has(error.code)){
    if(pending.kind==='prepare'&&error.code==='PROJECT_RUN_ACTIVE'){
     // The upload already handed its exact source to this durable request. Keep
     // that handoff retryable when another project task temporarily owns the slot.
     this.message=this.error(error,'submit')+' 原问题清单已保留，可先查看项目任务，结束后返回恢复原问题整理请求。';
     this.dialog?.close();this.paint();throw error;
    }
    const previous=this.snapshot(),{pending:removed,...next}=previous;
    const finish=this.finishRecovery(previous,next);
    if(!finish.ok){this.paint();throw error;}
    this.pending=undefined;
    if(finish.foreign){const fresh=await this.read();if(!this.live())return;this.restore(fresh);this.scanJournal();}
    if(error.code==='INPUT_REVISION_CONFLICT'||error.code==='INPUT_REQUIRED'){
     const fresh=await this.read();this.server=structuredClone(fresh);this.state!.runs=fresh.runs;this.state!.materials=fresh.materials;this.state!.prospectus=fresh.prospectus;this.conflict=fresh.revision!==this.state!.revision||!qaSameDraft(fresh.draft,this.state!.draft);
    }
    this.message=this.error(error,pending.kind==='draft'?'save':'submit');this.dialog?.close();this.paint();throw error;
   }
   // Unknown responses and idempotency conflicts retain the complete original request.
   this.pending=pending;this.message=this.error(error,pending.kind==='draft'?'save':'submit');this.dialog?.close();this.paint();throw error;
  }
 }
 private async answerRequestId(){
  // One immutable draft revision has one intent across pages. A deliberate next
  // round first saves a new revision, rather than rotating an uncertain key.
  const bytes=new TextEncoder().encode([this.owner,this.id,this.state!.revision].join('\0'));
  const hash=await crypto.subtle.digest('SHA-256',bytes);
  return 'qa-answer-'+[...new Uint8Array(hash)].map(n=>n.toString(16).padStart(2,'0')).join('');
 }
 private async startAnswer(){
  if(this.state!.draft.source&&!this.state!.draft.preparation_id){
   if(this.locked()||this.hasUploads())return;
   const issue=this.prospectusIssue();if(issue){this.status(issue);return;}
   await this.save();if(!this.live()||this.locked())return;
   const revision=this.state!.revision,draft=structuredClone(this.state!.draft);
   const submit=async()=>{
    if(this.state!.revision!==revision||!qaSameDraft(this.state!.draft,draft))throw new ApiError(409,'QUOTE_CHANGED');
    const request_id=await this.answerRequestId();if(!this.live()||this.locked())return;
    this.pending={kind:'answer',request:{request_id,expected_revision:revision,expected_points:serializeInt64(PROJECT_QA_LIST_PRICE.points),price_version:PROJECT_QA_LIST_PRICE.version}};
    if(!this.persist()){this.paint();return;}await this.sendPending();
   };
   const d=this.modal('确认回答整份问题清单',`<p>点击开始后识别全部问题、逐题回答，并将回答写回 Word 供下载。</p><button data-telemetry-id="project-qa-workspace.button-037" class="btn primary" id="qa-confirm">确认并开始</button>`);
   d.querySelector('#qa-confirm')!.addEventListener('click',()=>void this.act(submit,'submit'));
   return;
  }
  if(!isCnyPrice(this.state!.price)){
  if(this.locked()||this.hasUploads()||!this.state!.draft.questions.length)return;
  const issue=this.prospectusIssue();if(issue){this.status(issue);return;}
  const points=this.state!.draft.questions.length*60;
   await this.save();
   if(!this.live()||this.locked())return;
   const request_id=await this.answerRequestId();if(!this.live()||this.locked())return;
   this.pending={kind:'answer',request:{request_id,expected_revision:this.state!.revision,expected_points:serializeInt64(points),price_version:'project-qa-question-60-v1'}};
   if(!this.persist()){this.paint();return;}
   await this.sendPending();
   return;
  }
  if(this.locked()||this.hasUploads()||!this.state!.draft.questions.length)return;
  const issue=this.prospectusIssue();if(issue){this.status(issue);return;}
   const commercial=isCnyPrice(this.state!.price);
   if(commercial){await this.save();if(!this.live()||this.locked())return;}
   const count=this.state!.draft.questions.length,revision=this.state!.revision,draft=structuredClone(this.state!.draft);
   const quote=commercial?await this.request<Dto<'QaQuoteResponse'>>('POST','/quote',{expected_revision:revision,...(draft.included_followup_of?{included_followup_of:draft.included_followup_of}:{})}):undefined;
   if(!this.live()||this.state!.revision!==revision||!qaSameDraft(this.state!.draft,draft))throw new ApiError(409,'QUOTE_CHANGED');
   if(quote&&!scopeReady(quote)){const pending=this.modal(scopeStatusLabel(quote),scopeLifecycleHtml(quote)+'<button data-telemetry-id="project-qa-workspace.button-038" class="btn primary" id="qa-refresh-scope">刷新范围报价</button>');pending.querySelector('#qa-refresh-scope')!.addEventListener('click',()=>{pending.close();void this.act(()=>this.startAnswer(),'submit');});return;}
   const points=quote?.points??serializeInt64(BigInt(count)*int64(this.unitPoints)),priceVersion=quote?.price_version??this.state!.price.version,total=quote?displayPrice(quote,points):this.priceText(points);
   const submit=async()=>{
    if(quote&&!scopeReady(quote))throw new ApiError(409,'QUOTE_EXPIRED');
    if(this.state!.revision!==revision||!qaSameDraft(this.state!.draft,draft))throw new ApiError(409,'QUOTE_CHANGED');
    if(!commercial){await this.save();if(!this.live()||this.locked())return;}
    const request_id=await this.answerRequestId();if(!this.live()||this.locked())return;
    this.pending={kind:'answer',request:{request_id,expected_revision:this.state!.revision,expected_points:points,price_version:priceVersion,...(quote?.scope_quote_id?{scope_quote_id:quote.scope_quote_id}:{}),...(draft.included_followup_of?{included_followup_of:draft.included_followup_of}:{})}};
    if(!this.persist()){this.paint();return;}await this.sendPending();
   };
   if(isAutomaticCharge(quote)){await submit();return;}
   const d=this.modal('确认回填问题清单',`<p>本轮 <strong>${count} 个问题 · 总价 ${total}</strong>。</p>${scopeLinesHtml(quote)}<p>${wordScope}</p><p>${commercial?draft.included_followup_of?'本次为原单范围内补料或修正，服务端已核对原题和原要求，不新增收费。':'问题整理、资料引用、回复Word与待补清单包含；原要求内补证和平台纠错不重复收费。只有新事实或新范围才另行确认。开始时预留总价，按约定交付结算；未交付部分释放。':'开始时冻结积分；回答和待补材料清单写入Word并交付后扣费。失败或取消释放冻结积分。'}</p><button data-telemetry-id="project-qa-workspace.button-039" class="btn primary" id="qa-confirm">确认并开始 · ${total}</button>`);
   d.querySelector('#qa-confirm')!.addEventListener('click',()=>void this.act(submit,'submit'));
   if(quote){d.querySelector('#qa-confirm')!.before(document.createRange().createContextualFragment(scopeLifecycleHtml(quote)));guardScopeExpiry(d,[quote],'#qa-confirm');}
 }
 private result(r:QaRun){
  if(r.operation==='prepare')return this.preparationStatus(r);
  const questions=r.result?.questions??r.manifest.questions;
  const active=!terminal.has(r.state),follow=r.operation==='answer'?qaFollowupFor(r,this.state!.runs,this.id!):undefined;
  if(follow&&!this.followup.has(r.run_id))this.followup.set(r.run_id,new Set(follow.missingIds.length?follow.missingIds:questions.map(q=>q.id)));
  const selected=this.followup.get(r.run_id)??new Set<string>();
  const answers=r.result?.answers??[];
  const overview=!active&&follow?follow.error?`<section class="qa-result-overview" aria-label="本轮结果与下一步" data-qa-result-run="${esc(r.run_id)}"><h3>本轮结果与下一步</h3><p class="qa-warning">待补范围无法核实。${esc(follow.error)}</p><button data-telemetry-id="project-qa-workspace.button-040" class="btn secondary" id="qa-prepare-next" disabled>准备下一轮</button></section>`:`<section class="qa-result-overview" aria-label="本轮结果与下一步" data-qa-result-run="${esc(r.run_id)}"><h3>本轮结果与下一步</h3><p>原题 ${questions.length} 个 · 已有处理结果 ${answers.length} 个 · 待补材料 / 未回答 ${follow.missingIds.length} 个</p><div class="qa-result-navigation">${follow.missingIds.length?'<button data-telemetry-id="project-qa-workspace.button-041" class="btn secondary" id="qa-view-missing" '+(this.locked()||this.busy?'disabled':'')+'>查看待补问题</button>':''}<button data-telemetry-id="project-qa-workspace.button-042" class="btn secondary" id="qa-prepare-next" ${this.locked()||this.busy?'disabled':''}>${r.manifest.price_version===PROJECT_QA_LIST_PRICE.version?'重新回答整份清单':isCnyPrice(r.manifest)?'补充材料／原范围修正':'准备下一轮'}</button></div><p class="muted">${r.manifest.price_version===PROJECT_QA_LIST_PRICE.version?'下一轮将重新确认回答范围及所需积分。':isCnyPrice(r.manifest)?'原已付范围补料或纠错不新增收费；新事实、独立新增范围另行报价。':'先查看原题与待补材料；准备下一轮时仍需采用选题、核对参考方式和费用。'}</p></section>`:'';
  return `${r.operation==='answer'&&r.state==='succeeded'&&r.artifact_id?`<section class="qa-download-card" aria-label="下载回答文档"><div><h3>已回答的问题清单可下载</h3><p>${esc(r.manifest.source.filename)} · 含本轮回答及待补材料</p><a data-telemetry-id="project-qa-workspace.a-043" href="${esc(this.filesHref())}">查看项目文件</a></div><button data-telemetry-id="project-qa-workspace.button-044" class="btn primary" id="qa-download">下载已回答的问题清单（Word）</button></section>`:''}<div class="qa-run-head"><h3>回答问题并写回清单 · ${esc(runStateLabel[r.state as keyof typeof runStateLabel]??r.state)}</h3><p>${esc(date(r.created_at))} · ${questions.length?questions.length+' 题 · ':r.manifest.price_version===PROJECT_QA_LIST_PRICE.version?'整份清单识别与回答中 · ':''}${displayPrice(r.manifest,r.manifest.points)}</p><p>${int64(r.reserved_points)>0n?'已预留 '+(displayCharge(r.manifest,r.reserved_points))+'，交付后结算':int64(r.charged_points)>0n?'已结算 '+(displayCharge(r.manifest,r.charged_points)):'本次尚未扣费'}</p>${active?`<p role="status">${this.answerActivity(r)}</p>${['running','validating','delivering','settlement_pending'].includes(r.state)?'<progress aria-label="回答问题并写回问题清单"></progress>':''}<p>关闭页面后任务继续，原件与历史成果保留。</p>${['paused','awaiting_input'].includes(r.state)?`<button data-telemetry-id="project-qa-workspace.button-045" class="btn secondary" data-run-action="resume" ${this.pending?'disabled':''}>继续任务</button>`:''}<button data-telemetry-id="project-qa-workspace.button-046" class="text-button" data-run-action="cancel" ${this.pending?'disabled':''}>停止本轮</button>`:''}</div><p id="qa-word-scope" class="muted">${r.manifest.price_version===PROJECT_QA_LIST_PRICE.version?'全部问题回答后写回原清单并交付 Word。':wordScope}</p>${r.result?.warnings.map(w=>`<p class="qa-warning">${esc(preparationWarning(w))}</p>`).join('')??''}${r.error_code==='MATERIAL_UNREADABLE'?`<section class="qa-missing-list" aria-label="需要补充可读募集说明书"><h3>请补充可读取的募集说明书</h3><p>未能从“${esc(r.manifest.prospectus?.filename??'募集说明书')}”提取可引用正文。请上传可读取的 Word（.docx）；PDF 请先转换并核对文字、表格和排版，再采用新版本并重新回答。</p><p>本轮未生成回答文件，冻结积分将释放。</p><a data-telemetry-id="project-qa-workspace.a-047" class="btn secondary" href="${esc(this.href())}">返回准备，补充募集说明书</a></section>`:''}${this.missingMaterials(r)}${overview}${answers.length?`<p class="muted">回答草稿仍需人工审阅。</p>${answers.map(a=>`<details class="qa-answer" data-qa-answer-question="${esc(a.question_id)}" data-qa-answer-run="${esc(r.run_id)}" ${(this.answerDisclosures.get(r.run_id)?.get(a.question_id)??false)?'open':''}><summary data-telemetry-id="project-qa-workspace.summary-048"><b>原文段落 ${(questions.find(q=>q.id===a.question_id)?.start??0)+1}</b><span>${esc(questions.find(q=>q.id===a.question_id)?.question??'无法核实题目对应关系')}</span><small>${a.status==='missing'?'待补材料':'回答草稿'}</small></summary><div class="qa-answer-body">${reportBlocks(a.answer).map(reportBlockHtml).join('')}</div>${a.missing_materials.length?`<div class="qa-warning"><strong>需要补充</strong><ul>${a.missing_materials.map(m=>`<li>${esc(m)}</li>`).join('')}</ul></div>`:''}${a.approach?`<p>回答思路：${esc(a.approach)}</p>`:''}</details>`).join('')}`:''}${['failed','cancelled','rejected'].includes(r.state)?'<p role="alert">本轮未完成交付，未交付部分的预留将释放。原件和历次成果保留。</p>':''}${!active&&follow&&r.manifest.price_version!==PROJECT_QA_LIST_PRICE.version?`<details class="qa-followup" data-qa-followup-run="${esc(r.run_id)}" ${this.followupOpen.has(r.run_id)?'open':''}><summary data-telemetry-id="project-qa-workspace.summary-049">补充材料后重新回答</summary><h3 id="qa-followup-heading" tabindex="-1">补充材料，准备下一轮</h3><p>优先选择待补材料或未回答的问题。可调整选题；采用后仍需核对材料、参考方式和费用。</p>${follow.error?`<p role="alert">${esc(follow.error)}</p>`:''}<fieldset ${this.locked()||follow.error?'disabled':''}><legend>本轮要重新回答的问题</legend><div class="qa-followup-tools"><button data-telemetry-id="project-qa-workspace.button-050" class="text-button" id="qa-followup-missing">只选待补材料 / 未回答</button><button data-telemetry-id="project-qa-workspace.button-051" class="text-button" id="qa-followup-all">选择全部问题</button></div>${questions.map(q=>`<label><input data-telemetry-id="project-qa-workspace.input-052" type="checkbox" data-qa-followup value="${esc(q.id)}" ${selected.has(q.id)?'checked':''}><span><b>原文段落 ${q.start+1}${q.end>q.start?'–'+(q.end+1):''}</b> · ${follow.missingIds.includes(q.id)?'待补材料 / 未回答':'已有回答草稿'}<br>${esc(q.question)}</span></label>`).join('')}<p id="qa-followup-price">已选 ${selected.size} 题 · ${isCnyPrice(r.manifest)&&(int64(r.charged_points)>0n||r.manifest.included_followup_of)?'原单范围补料／修正 '+displayCharge(r.manifest,0)+'（服务端核对）':isCnyPrice(this.state!.price)?'下一轮依实际范围报价':'下一轮 '+this.priceText(BigInt(selected.size)*int64(this.unitPoints))}</p><button data-telemetry-id="project-qa-workspace.button-053" class="btn secondary" id="qa-continue" ${!selected.size?'disabled':''}>采用选中问题，准备下一轮</button></fieldset></details>`:''}`;
 }
 private missingMaterials(r:QaRun){
  if(r.operation!=='answer'||!terminal.has(r.state))return '';
  const questions=r.result?.questions??r.manifest.questions;
  const follow=qaFollowupFor(r,this.state!.runs,this.id!);
  if(follow.error)return '<section class="qa-missing-list"><h3>待补材料清单</h3><p>题目与回答的对应关系暂无法核实，请重新读取此版本。</p></section>';
  const answers=r.result?.answers??[];
  const missing=questions.filter(q=>follow.missingIds.includes(q.id));
  if(!terminal.has(r.state))return '';
  return `<section class="qa-missing-list" aria-label="待补材料清单"><header><h3>待补材料清单</h3><span>${missing.length?missing.length+' 个问题待补充':'暂无待补材料'}</span></header>${missing.length?`<p>补齐以下材料后，可选择对应问题生成新版本。</p><ol>${missing.map(q=>{const a=answers.find(a=>a.question_id===q.id);return `<li><h4>问题 ${questions.indexOf(q)+1} · ${esc(q.question)}</h4><ul>${a?.missing_materials.length?a.missing_materials.map(m=>`<li>${esc(m)}</li>`).join(''):'<li>本题尚未形成具体材料建议，请核对问题及现有材料后重新回答。</li>'}</ul></li>`;}).join('')}</ol>`:'<p>本轮未列出材料缺口，请下载文档核对回答及依据。</p>'}</section>`;
 }
 private bindResult(r:QaRun){
  const questions=r.result?.questions??r.manifest.questions;
  document.querySelector('#qa-download')?.addEventListener('click',()=>void this.act(async()=>{const a=await this.api.artifact(r.artifact_id!,this.controller.signal);if(a.artifact_id!==r.artifact_id||a.run_id!==r.run_id)throw new UserFacingError('当前回填 Word 与所选问答任务的对应关系无法核实，请重新读取后再下载。');const bytes=await this.api.artifactBytes(a,this.controller.signal);if(this.live())this.downloads.save(bytes,artifactFilename(a));},'download'));
  document.querySelectorAll<HTMLElement>('[data-run-action]').forEach(b=>b.addEventListener('click',()=>void this.act(async()=>{if(this.pending)return;await this.api.runAction(r.run_id,b.dataset.runAction as 'pause'|'resume'|'cancel',this.controller.signal);await this.refresh(true);})));
  document.querySelector('#qa-use-preparation')?.addEventListener('click',()=>{
   this.usePreparation(r);this.paint();
  });
  const follow=r.operation==='answer'?qaFollowupFor(r,this.state!.runs,this.id!):undefined;
  const followupDetails=document.querySelector<HTMLDetailsElement>('[data-qa-followup-run]');
  const openFollowup=()=>{if(followupDetails){this.followupOpen.add(r.run_id);followupDetails.open=true;}};
  followupDetails?.addEventListener('toggle',()=>{if(followupDetails.isConnected){if(followupDetails.open)this.followupOpen.add(r.run_id);else this.followupOpen.delete(r.run_id);}});
  document.querySelectorAll<HTMLDetailsElement>('[data-qa-answer-question]').forEach(row=>row.addEventListener('toggle',()=>{
   if(!this.live()||!row.isConnected||row.dataset.qaAnswerRun!==r.run_id)return;
   let saved=this.answerDisclosures.get(r.run_id);if(!saved){saved=new Map();this.answerDisclosures.set(r.run_id,saved);}saved.set(row.dataset.qaAnswerQuestion!,row.open);
  }));
  document.querySelector('#qa-prepare-next')?.addEventListener('click',()=>{
   if(!this.live()||this.busy||this.locked()||!follow||follow.error)return;
   if(r.manifest.price_version===PROJECT_QA_LIST_PRICE.version){
    this.state!.draft={source:structuredClone(r.manifest.source.asset),preparation_id:null,questions:[],materials:r.manifest.materials.map(m=>structuredClone(m.asset)),requirements:r.manifest.requirements,use_knowledge:false};
    this.needsKnowledgeChoice=false;this.sourceRun=r.run_id;this.changed();
    if(!this.cacheProblem)location.hash=this.href();else this.paint();return;
   }
   openFollowup();
   const heading=document.querySelector<HTMLElement>('#qa-followup-heading');heading?.focus({preventScroll:true});heading?.scrollIntoView({block:'start'});
  });
  document.querySelector('#qa-view-missing')?.addEventListener('click',()=>{
   if(!this.live()||this.busy||this.locked()||!follow||follow.error||!follow.missingIds.length)return;
   const candidates=questions.filter(q=>follow.missingIds.includes(q.id)),rows=[...document.querySelectorAll<HTMLDetailsElement>('[data-qa-answer-question]')].filter(row=>row.dataset.qaAnswerRun===r.run_id);
   let saved=this.answerDisclosures.get(r.run_id);if(!saved){saved=new Map();this.answerDisclosures.set(r.run_id,saved);}
   rows.filter(row=>follow.missingIds.includes(row.dataset.qaAnswerQuestion!)).forEach(row=>{saved!.set(row.dataset.qaAnswerQuestion!,true);row.open=true;});
   const first=candidates[0];if(!first)return;
   const target=rows.find(row=>row.dataset.qaAnswerQuestion===first.id)?.querySelector<HTMLElement>('summary')??[...document.querySelectorAll<HTMLInputElement>('[data-qa-followup]')].find(input=>input.value===first.id);
   if(target?.matches('[data-qa-followup]'))openFollowup();
   target?.focus({preventScroll:true});target?.scrollIntoView({block:'start'});
  });
  const updatePrice=()=>{
   const selected=this.followup.get(r.run_id)??new Set<string>();
   const label=document.querySelector('#qa-followup-price');if(label)label.textContent=`已选 ${selected.size} 题 · ${isCnyPrice(r.manifest)&&(int64(r.charged_points)>0n||r.manifest.included_followup_of)?'原单范围补料／修正 '+displayCharge(r.manifest,0)+'（服务端核对）':isCnyPrice(this.state!.price)?'下一轮依实际范围报价':'下一轮 '+this.priceText(BigInt(selected.size)*int64(this.unitPoints))}`;
   const button=document.querySelector<HTMLButtonElement>('#qa-continue');if(button)button.disabled=this.locked()||!!follow?.error||!selected.size;
  };
  document.querySelectorAll<HTMLInputElement>('[data-qa-followup]').forEach(input=>input.addEventListener('change',()=>{
   if(this.locked())return;
   const selected=this.followup.get(r.run_id)!;if(input.checked)selected.add(input.value);else selected.delete(input.value);updatePrice();
  }));
  const choose=(ids:string[])=>{if(this.locked())return;this.followup.set(r.run_id,new Set(ids));document.querySelectorAll<HTMLInputElement>('[data-qa-followup]').forEach(input=>input.checked=ids.includes(input.value));updatePrice();};
  document.querySelector('#qa-followup-missing')?.addEventListener('click',()=>choose(follow?.missingIds??[]));
  document.querySelector('#qa-followup-all')?.addEventListener('click',()=>choose(questions.map(q=>q.id)));
  document.querySelector('#qa-continue')?.addEventListener('click',()=>{
   if(this.busy||this.locked()||!follow||follow.error)return;
   const selected=this.followup.get(r.run_id)!,selectedQuestions=questions.filter(q=>selected.has(q.id));
   if(!selectedQuestions.length)return;
   this.state!.draft=r.manifest.price_version===PROJECT_QA_LIST_PRICE.version?{source:structuredClone(r.manifest.source.asset),preparation_id:null,questions:[],materials:r.manifest.materials.map(m=>structuredClone(m.asset)),requirements:r.manifest.requirements,use_knowledge:false}:{...(isCnyPrice(r.manifest)&&r.state==='succeeded'&&(int64(r.charged_points)>0n||r.manifest.included_followup_of)?{included_followup_of:r.manifest.included_followup_of??r.run_id}:{}),preparation_id:r.manifest.preparation_id,questions:structuredClone(selectedQuestions),materials:r.manifest.materials.map(m=>structuredClone(m.asset)),requirements:r.manifest.requirements,use_knowledge:false};
   this.needsKnowledgeChoice=false;this.sourceRun=r.run_id;this.changed();
   if(!this.cacheProblem)location.hash=this.href();else this.paint();
  });
 }
 private async refresh(owned=false){
  try{
   const fresh=await this.read();if(!this.live())return;
   if(!owned&&(this.busy||this.dialog?.open)){this.poll();return;}
   // A valid read resolves only the polling error, not unconfirmed saves or submissions.
   this.readProblem='';
   this.server=structuredClone(fresh);
   if(!this.dirty&&!this.pending&&!this.conflict&&!this.cacheProblem)this.restore(fresh);
   else{this.state!.runs=fresh.runs;this.state!.materials=fresh.materials;this.state!.prospectus=fresh.prospectus;}
   this.prepareCurrentRun();this.paint();
  }catch(e){if(this.live()){this.readProblem=this.error(e,'read');this.syncStatus();this.poll();}}
 }
 private poll(){this.timer=setTimeout(()=>{if(this.live()&&!this.busy&&!this.dialog?.open)void this.refresh();else if(this.live())this.poll();},3000);}
 private modal(title:string,body:string){
  this.dialog?.remove();const d=document.createElement('dialog');d.className='pf-modal qa-modal';
  d.innerHTML=`<header><h2>${esc(title)}</h2><button data-telemetry-id="project-qa-workspace.button-054" class="icon-btn" data-close aria-label="关闭">×</button></header>${body}<p role="status"></p>`;
  document.body.append(d);d.showModal();
  d.querySelector('[data-close]')!.addEventListener('click',()=>{if(!this.busy)d.close();});
  d.addEventListener('cancel',e=>{if(this.busy)e.preventDefault();});
  d.addEventListener('close',()=>d.remove());this.dialog=d;return d;
 }
 private newProject(){const d=this.modal('新建项目',`<form data-telemetry-id="project-qa-workspace.form-055"><label>项目名称<input data-telemetry-id="project-qa-workspace.input-056" name="name" required maxlength="200"></label><label>发行人全称<input data-telemetry-id="project-qa-workspace.input-057" name="issuer_name" required maxlength="200"></label><label>市场<select data-telemetry-id="project-qa-workspace.select-058" name="market">${Object.entries(MARKET_LABELS).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label><label>品种<select data-telemetry-id="project-qa-workspace.select-059" name="offering"></select></label><button data-telemetry-id="project-qa-workspace.button-060" class="btn primary">创建项目并开始问答</button></form>`),market=d.querySelector<HTMLSelectElement>('[name=market]')!,offering=d.querySelector<HTMLSelectElement>('[name=offering]')!,id=crypto.randomUUID();const sync=()=>{offering.innerHTML=MARKET_OFFERINGS[market.value as keyof typeof MARKET_OFFERINGS].map(v=>`<option value="${v}">${OFFERING_LABELS[v]}</option>`).join('');};sync();market.addEventListener('change',sync);d.querySelector('form')!.addEventListener('submit',e=>{e.preventDefault();const f=new FormData(e.target as HTMLFormElement);void this.act(async()=>{const p=await this.api.request<Dto<'ProjectResponse'>>('POST','/projects',{creation_request_id:id,kind:'qa',name:f.get('name'),issuer_name:f.get('issuer_name'),market:f.get('market'),offering:f.get('offering')},{},this.controller.signal);if(this.live()){d.close();location.hash='qa?project='+p.project_id;}},'submit');});}
 private hasUploads(){return !!this.uploadProblem||!!this.uploadEnvelopes.length||!!this.uploadSelections.length;}
 private scanUploads(){
  if(!this.uploadJournal)return;
  const saved=this.uploadJournal.readAll();if(saved.status!=='valid'){this.uploadProblem='原问答上传记录无法可靠读取。请保留文件，恢复浏览器本机存储后重新打开。';return;}
  this.uploadEnvelopes=saved.value;this.uploadProblem='';
  try{
   for(const kind of ['source','supplement'] as const){
    const records=this.uploadCore.get(kind)?.list();if(!records){this.uploadProblem='尚未核实当前账号，不能开始或恢复问答上传。';return;}
    for(const record of records){const e=saved.value.find(e=>e.kind===kind&&e.items.some(i=>i.id===record.id));
     if(!e||!qaUploadRecordMatches(e,e.items.findIndex(i=>i.id===record.id),record)){this.uploadProblem='上传原文件与问答准备的关联无法核实。材料尚未加入任何新一轮，请保留记录并联系支持。';return;}
    }
   }
  }catch(error){this.uploadProblem=this.error(error,'read');}
 }
 private originalEnvelope(id:string){
  const saved=this.uploadJournal?.readAll();if(saved?.status!=='valid')throw new UserFacingError('无法可靠读取原问答上传准备，未继续保存。');
  const e=saved.value.find(e=>e.id===id);if(!e)throw new UserFacingError('原问答上传准备已在其他页面移除，未重新上传或加入当前轮。');return e;
 }
 private retainUpload(e:QaUploadEnvelope,previous:QaUploadEnvelope|null){
  const result=this.uploadJournal?.save(e,previous);if(result?.status!=='valid')throw new UserFacingError(result?.status==='conflict'?'另一页面已改变原上传准备，当前材料未加入其他轮。':'无法可靠保存原问答上传记录，请保留原文件后重试确认。');
  this.scanUploads();return result.value;
 }
 private uploadItem(e:QaUploadEnvelope,index:number){
  const item=e.items[index],legacy=!item.material&&legacyOfficeUploadFormat(item.declaration.filename,item.declaration.media_type)==='xls'?'xls':undefined;
  const formatIssue=e.kind==='source'?qaCoreUploadIssue(item.declaration.filename,'source',item.declaration.media_type):null;
  const state=item.applied?'已加入原准备，待清理本机上传记录':e.handedOff?'旧版处理请求已保留，请核对原请求':item.material?'服务器已确认保存原文件；尚需确认加入当前准备':legacy?'文件格式不受支持，尚未继续上传。':'重试会先确认保存结果，需要原文件时再重新选择。';
  const actions=item.applied||e.handedOff||legacy||formatIssue?'':`<button data-telemetry-id="project-qa-workspace.button-061" class="bb-upload-action bb-upload-action--primary btn secondary" data-qa-upload-action="resume" data-operation="${esc(item.id)}" ${index>0&&!e.items[index-1].applied||!!this.pending?'disabled':''}>确认原上传并加入准备</button>${this.uploadNeedsFile.has(item.id)?`<label data-upload-picker class="bb-upload-picker bb-upload-picker--compact btn secondary">重新选择原文件<input data-telemetry-id="project-qa-workspace.input-062" type="file" data-qa-upload-reselect="${esc(item.id)}" accept="${qaUploadAccept(e.kind)}" aria-label="重新选择原文件 ${esc(item.declaration.filename)}"><span data-upload-picker-error role="alert" hidden></span></label>`:''}`;
  const progress=this.fileProgress.get(item.id),error=this.uploadErrors.get(item.id)??(legacy?legacyOfficeUploadMessage(legacy):formatIssue??undefined);
  return uploadFileRowHtml({tag:'article',attributes:`data-qa-upload-id="${esc(item.id)}"`,filename:item.declaration.filename,metadata:(e.kind==='source'?'问题清单':'其他项目材料')+' · '+Math.max(1,Math.ceil(item.declaration.byte_size/1024))+' KB',progress,showProgress:!legacy&&!formatIssue,error,paused:!this.busy&&!item.material,complete:!!item.material,status:error?error+' 请先取消本次上传，再选择转换后的文件。':progress?.message??state,actions});
 }
 private uploadRows(kind:QaUploadKind){
  const issue=this.selectionIssues.get(kind);
  const errors=this.uploadSelections.map((s,index)=>({s,index})).filter(({s})=>s.kind===kind).map(({s,index})=>`<article class="qa-upload-recovery bb-upload-file"><strong>${esc(s.name)}</strong><p role="alert">${esc(s.message)}</p><button data-telemetry-id="project-qa-workspace.button-063" class="bb-upload-action text-button" data-qa-selection="${index}">移除此本机选择</button></article>`).join('');
  return `${issue?`<p class="qa-warning" role="alert">${esc(issue)}</p>`:''}${kind==='source'&&this.uploadProblem?`<p class="qa-warning" role="alert">${esc(this.uploadProblem)}</p>`:''}${errors}${this.uploadEnvelopes.filter(e=>e.kind===kind).map(e=>`<div class="qa-upload-recovery" data-qa-upload-batch="${esc(e.id)}"><p ${this.busy?'hidden':''}>${e.kind==='source'?'问题清单上传待确认。':'补充材料上传待确认。'}</p>${e.items.map((_item,index)=>this.uploadItem(e,index)).join('')}<button data-telemetry-id="project-qa-workspace.button-064" class="bb-upload-action text-button" data-qa-upload-stop="${esc(e.id)}">${e.handedOff||e.items.every(i=>i.applied)?'完成':'取消本次上传'}</button><small>取消不会删除已保存文件或已提交任务。</small></div>`).join('')}`;
 }
 private bindUploads(){
  document.querySelectorAll<HTMLElement>('[data-qa-upload-action]').forEach(button=>button.addEventListener('click',()=>void this.act(async()=>{
   const id=button.dataset.operation!,e=this.uploadEnvelopes.find(e=>e.items.some(i=>i.id===id));if(!e)return;
   try{if(button.dataset.qaUploadAction==='prepare')await this.continueSource(e.id);else{await this.resumeUpload(e.id,e.items.findIndex(i=>i.id===id));await this.saveUploadedDraft();}}
   catch(error){if(this.live()){this.uploadErrors.set(id,this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save'));this.message=this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save');}}
   if(this.live()){this.scanUploads();this.paint();}
  },button.dataset.qaUploadAction==='prepare'?'submit':'save')));
  document.querySelectorAll<HTMLInputElement>('[data-qa-upload-reselect]').forEach(input=>input.addEventListener('change',()=>{const file=input.files?.[0],id=input.dataset.qaUploadReselect!,e=this.uploadEnvelopes.find(e=>e.items.some(i=>i.id===id));if(!file||!e)return;this.uploadFiles.set(id,file);void this.act(async()=>{
   try{await this.resumeUpload(e.id,e.items.findIndex(i=>i.id===id),file);await this.saveUploadedDraft();}catch(error){if(this.live()){this.uploadErrors.set(id,this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save'));this.message=this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save');}}
   if(this.live()){this.scanUploads();this.paint();}
  },'save');}));
  document.querySelectorAll<HTMLElement>('[data-qa-upload-stop]').forEach(button=>button.addEventListener('click',()=>void this.act(async()=>{await this.stopUploads(button.dataset.qaUploadStop!);if(this.live())this.paint();})));
  document.querySelectorAll<HTMLElement>('[data-qa-selection]').forEach(button=>button.addEventListener('click',()=>{this.uploadSelections.splice(Number(button.dataset.qaSelection),1);this.paint();}));
 }
 private async startUploads(files:File[],kind:QaUploadKind){
  let envelope:QaUploadEnvelope|undefined;
  this.selectionIssues.delete(kind);
  for(const file of files){const issue=qaUploadIssue(file,kind);if(issue){this.selectionIssues.set(kind,file.name+'：'+issue);this.message='';this.paint();return;}}
  try{
   if(this.locked()||this.hasUploads())throw new UserFacingError('请先确认原上传或停止本机后续保存，再选择新文件。');
   if(!this.owner||!this.uploadCore.has(kind))throw new UserFacingError('尚未核实当前账号，未建立上传会话。');
   if(kind==='supplement'&&this.state!.draft.materials.length+files.length>50)throw new UserFacingError('每轮最多参考 50 份材料，请先核对材料数量。');
   if(!this.persist())throw new UserFacingError(this.cacheProblem);
   this.preparingUpload=files[0];this.paint();
   const base=this.snapshot(),declarations:Dto<'UploadCreateRequest'>[]=[];
   for(const file of files){const media=qaUploadMedia(file.name,kind)!;
    const sha256=[...new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer()))].map(v=>v.toString(16).padStart(2,'0')).join('');
    if(!this.live())return;declarations.push({...(media==='application/msword'?{conversion_target:'docx' as const}:{}),filename:file.name,media_type:media,role:'other',sha256,byte_size:file.size});
   }
   if(!this.cacheMatches()||!qaUploadSame(base,this.snapshot()))throw new UserFacingError('准备内容已在文件核对期间改变，未开始上传。');
   envelope=qaUploadEnvelope(this.owner,this.id!,kind,base,declarations);envelope=this.retainUpload(envelope,null);
   for(const [index,item] of envelope.items.entries()){this.uploadFiles.set(item.id,files[index]);this.uploadCore.get(kind)!.begin(item.declaration,qaUploadContext(envelope,index),item.id);}
   this.preparingUpload=undefined;this.scanUploads();this.paint();
   for(let index=0;index<envelope.items.length;index++)await this.resumeUpload(envelope.id,index,files[index]);
   await this.saveUploadedDraft();
  }catch(error){if(this.live()){
   this.message=this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save');
   this.preparingUpload=undefined;
    if(!envelope)this.uploadSelections.push(...files.map(file=>({kind,name:file.name,message:this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save')})));
   else if(kind==='source'&&this.pending?.kind==='prepare'&&this.pending.request.request_id===envelope.prepareRequestId){/* Original prepare journal owns this uncertainty. */}
   else{try{const unresolved=this.originalEnvelope(envelope.id).items.find(i=>!i.applied);if(unresolved)this.uploadErrors.set(unresolved.id,this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save'));}
    catch{this.uploadSelections.push(...files.map(file=>({kind,name:file.name,message:this.error(error,this.pending&&this.pending.kind!=='draft'?'submit':'save')})));}}
  }}
  if(this.live()){this.scanUploads();this.paint();}
 }
 private async saveUploadedDraft(){
  if(!this.live()||this.hasUploads())return;
  await this.save();
  if(this.live()&&!this.pending)this.message='材料已保存，尚未开始回答。补齐材料后请点击“开始回答”。';
 }
 private async resumeUpload(envelopeId:string,index:number,file?:File){
  if(this.pending)throw new UserFacingError('原问答请求尚未核实，请先通过原请求恢复入口继续。');
  let e=this.originalEnvelope(envelopeId),item=e.items[index];if(!item)throw new UserFacingError('无法核实原上传文件。');
  if(item.applied||e.handedOff){await this.cleanUploads(e);return;}
  const legacy=legacyOfficeUploadFormat(item.declaration.filename,item.declaration.media_type);
  if(!item.material&&legacy==='xls')throw new UserFacingError(legacyOfficeUploadMessage(legacy)+' 请先取消本次上传，再选择转换后的文件。');
  if(e.kind==='source'){const issue=qaCoreUploadIssue(item.declaration.filename,'source',item.declaration.media_type);if(issue)throw new UserFacingError(issue);}
  if(index>0&&!e.items[index-1].applied)throw new UserFacingError('请先完成这一批中的前一份原材料。');
  const core=this.uploadCore.get(e.kind)!;const record=core.list().find(r=>r.id===item.id);
  if(!record||!qaUploadRecordMatches(e,index,record))throw new UserFacingError('原上传记录已丢失或关联不一致，已停止；不会重新建立上传或套用当前准备。');
  let material:Dto<'MaterialResponse'>;
  this.uploadErrors.delete(item.id);
  const report=(p:FileUploadProgress)=>{if(!this.live())return;this.fileProgress.set(item.id,p);this.scanUploads();this.paint();};
  try{material=await core.resume(item.id,{file:file??this.uploadFiles.get(item.id),signal:this.controller.signal,status:message=>report(uploadActivity(message)),progress:(loaded,total)=>report(uploadTransfer(loaded,total))});}
  catch(error){if(error instanceof UploadRecoveryNeedsFileError)this.uploadNeedsFile.add(item.id);throw error;}
  if(!this.live())return;
  e=this.originalEnvelope(envelopeId);item=e.items[index];
  if(e.kind==='source'){const issue=qaCoreDocumentIssue(material.filename,'source',material.media_type);if(issue)throw new UserFacingError(issue);}
  if(item.material&&!qaUploadMaterialMatches(item.material,material))throw new UserFacingError('原文件的已保存版本发生变化，未替换引用。');
  if(!item.material){const next=structuredClone(e);next.items[index].material=material;e=this.retainUpload(next,e);item=e.items[index];}
  this.uploadErrors.delete(item.id);this.uploadNeedsFile.delete(item.id);this.uploadFiles.delete(item.id);
  const expected=qaUploadExpected(e),next=qaUploadExpected(e,index),fresh=await this.read();if(!this.live())return;
  if(fresh.revision!==e.base.revision)throw new UserFacingError('服务器中的原准备内容已变化。文件已保存，但没有加入当前另一轮；请核对原轮次或停止本机后续保存。');
  const local=this.cache!.read(),snapshot=this.snapshot();
  if(local.status!=='valid'||(!qaUploadSame(local.value,expected)&&!qaUploadSame(local.value,next))||(!qaUploadSame(snapshot,expected)&&!qaUploadSame(snapshot,next)))throw new UserFacingError('原问题、材料或回答要求已在其他页面改变。文件已保存，但没有覆盖当前准备。');
  const saved=this.cache!.save(next,local.value);if(saved.status!=='valid')throw new UserFacingError('材料已保存，但原准备的本机保存尚未确认；请保留记录后重试。');
  this.cached=saved.value;this.adoptLocal(saved.value);this.dirty=true;this.server=structuredClone(fresh);
  const asset=qaUploadAsset(this.id!,material);if(!this.state!.materials.some(m=>key(m.asset)===key(asset)))this.state!.materials.push({filename:material.filename,asset,...(material.source_document?{source_document:material.source_document}:{})});
  const accepted=structuredClone(e);accepted.items[index].applied=true;e=this.retainUpload(accepted,e);
  await core.forget(item.id);if(!this.live())return;
  await this.cleanUploads(e);
 }
 private async cleanUploads(e:QaUploadEnvelope){
  if(!e.handedOff&&!e.items.every(i=>i.applied)){this.scanUploads();return;}
  for(const item of e.items)await this.uploadCore.get(e.kind)!.forget(item.id);
  if(!this.live())return;const result=this.uploadJournal!.remove(e);if(result.status!=='valid')throw new UserFacingError('原材料或识别请求已可靠保存，本机记录清理尚待核对。');this.scanUploads();
 }
 private async stopUploads(id:string){
  const e=this.originalEnvelope(id);for(const item of e.items)await this.uploadCore.get(e.kind)!.forget(item.id);
  if(!this.live())return;const result=this.uploadJournal!.remove(e);if(result.status!=='valid')throw new UserFacingError('本机原上传记录清理尚未确认，请重新读取后核对。');
  for(const item of e.items){this.uploadFiles.delete(item.id);this.uploadErrors.delete(item.id);this.uploadNeedsFile.delete(item.id);}
  this.scanUploads();this.message='已停止本机后续保存。服务器已收到的文件、已保存准备和已提交请求继续保留。';
 }
 private async continueSource(id:string){
  let e=this.originalEnvelope(id);if(e.kind!=='source')return;
  if(e.handedOff){await this.cleanUploads(e);this.paint();return;}
  const item=e.items[0];if(!item.material)throw new UserFacingError('请先确认原问题清单文件已保存。');
  const request={request_id:e.prepareRequestId!,source:qaUploadAsset(this.id!,item.material)};
  const originals=this.journal!.readAll();if(originals.status!=='valid')throw new UserFacingError('无法核实原文件处理请求记录，未重新提交。');
  const retained=originals.values.find(v=>v.pending?.kind==='prepare'&&v.pending.request.request_id===request.request_id);
  if(retained){
   if(retained.pending?.kind!=='prepare'||!qaUploadSame(retained,{...e.base,pending:{kind:'prepare',request}}))throw new UserFacingError('原识别请求与已保存文件或原准备内容不一致，未替换请求。');
   if(this.pending&&JSON.stringify(this.pending)!==JSON.stringify(retained.pending))throw new UserFacingError('请先核对当前原请求，不能替换为另一项识别。');
   this.adoptLocal(retained);this.detachedPending=true;this.journalChoices=[];this.cacheProblem='';
   const handed=structuredClone(e);handed.handedOff=true;e=this.retainUpload(handed,e);await this.cleanUploads(e);
   this.message='原文件处理请求已恢复。请使用“恢复或提交原请求”核对同一请求，尚未自动提交。';this.paint();return;
  }
  if(this.locked()||!this.cacheMatches()||!qaUploadSame(this.snapshot(),e.base))throw new UserFacingError('原问答准备已改变。文件已保存，但没有开始另一轮识别。');
  await this.resumeUpload(e.id,0);if(!this.live())return;e=this.originalEnvelope(id);
  const fresh=await this.read();if(!this.live())return;if(fresh.revision!==e.base.revision)throw new UserFacingError('原问答准备的服务器版本已变化，请核对后重新准备；未开始识别。');
  this.pending={kind:'prepare',request};if(!this.persist()){this.paint();return;}
  const handed=structuredClone(e);handed.handedOff=true;e=this.retainUpload(handed,e);await this.cleanUploads(e);
  if(this.live())await this.sendPending();
 }
}
