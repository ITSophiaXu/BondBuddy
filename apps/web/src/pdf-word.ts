import {PdfWordJobSchema,PdfWordCapabilitySchema,PdfWordListSchema,type PdfWordJob} from '@bondbuddy/contracts';
import {Value} from '@sinclair/typebox/value';
import {ApiClient,ApiError,friendlyError} from './api.js';
import {esc} from './ui.js';
import './pdf-word.css';

const labels:Record<PdfWordJob['state'],string>={uploading:'上传未完成',ready:'待开始',queued:'排队中',processing:'正在转换',completed:'可下载',partial:'部分完成',failed:'转换未完成',uncertain:'部分识别结果待核实',cancelled:'已取消'};
const active=(j:PdfWordJob)=>['queued','processing'].includes(j.state);
export class PdfWordPage{
 private controller=new AbortController();private timer?:ReturnType<typeof setTimeout>;private jobs:PdfWordJob[]=[];private selected?:string;private busy=false;private transferring=false;private error='';private maxBytes=0;private maxPages=0;private enabled=false;
 private file?:File;private requestId=crypto.randomUUID();private progress='';
 constructor(private api:ApiClient,private shell:(html:string,section:string)=>void,private current:()=>boolean,query:URLSearchParams){this.selected=query.get('conversion')??undefined;}
 dispose(){this.controller.abort();clearTimeout(this.timer);}
 get hasUnconfirmed(){return this.transferring;}
 async beforeLeave(){return !this.transferring||window.confirm('文件尚未上传完成，离开后需要重新上传。是否离开？');}
 async render(){
  try{const c=await this.api.request('GET','/document-conversions/capability',undefined,{},this.controller.signal);if(!Value.Check(PdfWordCapabilitySchema,c))throw new ApiError(0,'DATA_UNAVAILABLE');this.enabled=c.enabled;this.maxBytes=c.max_bytes;this.maxPages=c.max_pages;if(this.enabled)await this.load();}
  catch(e){this.error=friendlyError(e,'action');}
  if(this.current()){this.paint();this.poll();}
 }
 private async load(){const value=await this.api.request('GET','/document-conversions',undefined,{},this.controller.signal);if(!Value.Check(PdfWordListSchema,value))throw new ApiError(0,'DATA_UNAVAILABLE');this.jobs=value.items;if(this.selected&&!this.jobs.some(j=>j.conversion_id===this.selected)){const job=await this.api.request('GET',`/document-conversions/${encodeURIComponent(this.selected)}`,undefined,{},this.controller.signal);if(Value.Check(PdfWordJobSchema,job))this.jobs.unshift(job);}}
 private poll(){clearTimeout(this.timer);if(!this.current()||this.controller.signal.aborted||!this.jobs.some(active))return;this.timer=setTimeout(()=>{void this.load().then(()=>{if(this.current()){this.error='';this.paint();}}).catch(e=>{if(this.current()){this.error=friendlyError(e,'action');this.paint();}}).finally(()=>this.poll());},3000);}
 private paint(){
  if(!this.current())return;const job=this.jobs.find(j=>j.conversion_id===this.selected);
  this.shell(`<section class="pdf-word-page"><div class="page-heading"><h1>PDF 转 Word</h1><p>将扫描 PDF 转为可编辑 Word，下载后在本地核对和修改。</p></div>${this.error?`<p class="error" role="alert">${esc(this.error)}</p>`:''}${!this.enabled?'<p>PDF 转换工具暂未开放，请稍后再试。</p>':`
   ${job?this.result(job):''}<section class="card"><h2>${job?'转换其他 PDF':'选择 PDF'}</h2><p>每份不超过 ${Math.floor(this.maxBytes/1024/1024)} MB、${this.maxPages} 页。转换在后台进行，开始后可稍后回来下载。</p><label class="pdf-word-file">PDF 文件<input data-telemetry-id="pdf-word-file" type="file" accept=".pdf,application/pdf" ${this.busy?'disabled':''} /></label>${this.file?`<p>${esc(this.file.name)}</p>`:''}${this.progress?`<p role="status" data-upload-progress>${esc(this.progress)}</p>`:''}<div class="pdf-word-actions"><button data-telemetry-id="pdf-word-upload" type="button" class="btn secondary" data-upload ${!this.file||this.busy?'disabled':''}>上传文件</button></div></section>
   <section class="card"><div class="pdf-word-heading"><h2>转换记录</h2><button data-telemetry-id="pdf-word-refresh" class="text-button" type="button" data-refresh ${this.busy?'disabled':''}>刷新</button></div>${!this.jobs.length?'<p>暂无转换记录。</p>':`<ul class="pdf-word-records">${this.jobs.map(j=>`<li><button data-telemetry-id="pdf-word-record" type="button" class="text-button" data-job="${esc(j.conversion_id)}">${esc(j.filename)}</button><span>${labels[j.state]}</span></li>`).join('')}</ul>`}</section>`}</section>`,'tools');
  const host=document.querySelector<HTMLElement>('.pdf-word-page');if(!host)return;
  host.querySelector('input')?.addEventListener('change',e=>{this.file=(e.target as HTMLInputElement).files?.[0];this.requestId=crypto.randomUUID();this.error='';if(this.file&&(!/\.pdf$/i.test(this.file.name)||this.file.size<1||this.file.size>this.maxBytes)){this.error='请选择限制大小内的 PDF 文件。';this.file=undefined;}this.paint();});
  host.querySelector('[data-upload]')?.addEventListener('click',()=>{void this.action(()=>this.upload());});
  host.querySelector('[data-refresh]')?.addEventListener('click',()=>{void this.action(()=>this.load());});
  host.querySelectorAll<HTMLButtonElement>('[data-job]').forEach(b=>b.addEventListener('click',()=>{this.selected=b.dataset.job;this.paint();}));
  host.querySelector('[data-start]')?.addEventListener('click',()=>{if(job)void this.action(async()=>{await this.api.request('POST',`/document-conversions/${job.conversion_id}/start`,undefined,{},this.controller.signal);await this.load();});});
  host.querySelector('[data-cancel]')?.addEventListener('click',()=>{if(job)void this.action(async()=>{await this.api.request('POST',`/document-conversions/${job.conversion_id}/cancel`,undefined,{},this.controller.signal);await this.load();});});
  host.querySelectorAll<HTMLButtonElement>('[data-download]').forEach(b=>b.addEventListener('click',()=>{if(job)void this.action(async()=>{const source=b.dataset.download==='source',bytes=await this.api.pdfWordBytes(job.conversion_id,source,this.controller.signal);if(!this.current())return;const url=URL.createObjectURL(bytes),a=document.createElement('a');a.dataset.telemetryId='pdf-word-save-file';a.href=url;a.download=source?job.filename:job.filename.replace(/\.pdf$/i,'')+(job.state==='completed'?'_转换稿':'_部分工作稿')+'.docx';a.click();setTimeout(()=>URL.revokeObjectURL(url),60000);});}));
 }
 private result(j:PdfWordJob){
  const path=`#/projects/${encodeURIComponent(j.project_id??'')}?step=materials`;
  return `<section class="card pdf-word-result"><h2>${labels[j.state]}</h2><p>${esc(j.filename)}</p>${j.project_id?`<p class="pdf-word-context">来源项目材料类型：${j.role==='audit'?'审计报告':'项目材料'}</p>`:''}<p role="status">${j.page_count?`已完成 ${j.completed_pages} / ${j.page_count} 个源文件页面`:'开始后将检查全文页数和版式。'}</p>${j.failed_pages.length?`<p class="error">未完成页面：${j.failed_pages.join('、')}。${j.state==='uncertain'?'部分识别结果待核实，系统不会自动重复提交。':'已保留可读内容，请补充对应页面。'}</p>`:''}${j.state==='failed'?'<p class="error">本次未生成完整 Word。请检查文件是否加密、页数是否超限，或稍后联系支持。</p>':''}${j.downloadable?'<p>请在本地 Word 中对照原 PDF 核对金额、表格和单位，必要时修改，再上传为项目材料。</p>':''}<p class="pdf-word-muted">记录保留至 ${esc(new Date(j.expires_at).toLocaleString('zh-CN'))}。下载不代表已核对。</p><div class="pdf-word-actions">${j.project_id?`<a data-telemetry-id="pdf-word-return" class="btn secondary" href="${path}">返回原项目</a>`:''}${j.state!=='uploading'?'<button data-telemetry-id="pdf-word-source" type="button" class="btn secondary" data-download="source">下载原 PDF</button>':''}${j.state==='ready'?`<button data-telemetry-id="pdf-word-start" type="button" class="btn primary" data-start ${this.busy?'disabled':''}>开始转换</button>`:''}${active(j)?`<button data-telemetry-id="pdf-word-cancel" type="button" class="btn secondary" data-cancel ${this.busy?'disabled':''}>取消后续处理</button>`:''}${j.downloadable?`<button data-telemetry-id="pdf-word-download" type="button" class="btn primary" data-download="word" ${this.busy?'disabled':''}>${j.state==='completed'?'下载 Word':'下载部分工作稿'}</button>`:''}</div></section>`;
 }
 private async upload(){const file=this.file;if(!file)return;this.transferring=true;
  try{this.progress='正在准备文件…';this.paint();const bytes=await file.arrayBuffer(),sha=[...new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))].map(b=>b.toString(16).padStart(2,'0')).join('');const job=await this.api.request('POST','/document-conversions',{request_id:this.requestId,filename:file.name,byte_size:file.size,sha256:sha},{},this.controller.signal);if(!Value.Check(PdfWordJobSchema,job))throw new ApiError(0,'DATA_UNAVAILABLE');this.selected=job.conversion_id;await this.api.uploadBytes(`/api/v1/document-conversions/${job.conversion_id}/bytes`,file,(loaded,total)=>{this.progress=`上传 ${Math.min(100,Math.round(loaded/total*100))}%`;const status=document.querySelector('.pdf-word-page [data-upload-progress]');if(status)status.textContent=this.progress;},this.controller.signal);this.file=undefined;this.requestId=crypto.randomUUID();this.progress='文件已保存，点击“开始转换”后处理。';await this.load();}
  finally{this.transferring=false;}
 }
 private async action(work:()=>Promise<void>){if(this.busy)return;this.busy=true;this.error='';this.paint();try{await work();}catch(e){if(!this.controller.signal.aborted)this.error=friendlyError(e,'action');}finally{this.busy=false;if(this.current()){this.paint();this.poll();}}}
}
