import { PDF_WORD_ELECTRONIC_ONLY } from '@bondbuddy/contracts';
import type {PdfWordJob} from '@bondbuddy/contracts';
import type {ApiClient} from './api.js';
import {esc} from './ui.js';
const offers=new Map<string,PdfWordJob>();
const shown=new Set<string>();
export const pdfWordUploadHref=(owner:string,uploadId:string|undefined)=>uploadId&&offers.has(owner+':'+uploadId)?'#/tools/pdf-word?conversion='+encodeURIComponent(offers.get(owner+':'+uploadId)!.conversion_id)+'&project='+encodeURIComponent(offers.get(owner+':'+uploadId)!.project_id??''):null;
export async function offerPdfWord(api:ApiClient,owner:string,projectId:string,uploadId:string,current:()=>boolean){
 if(PDF_WORD_ELECTRONIC_ONLY)return;
 const key=owner+':'+uploadId;
 const response=await api.request<{items:PdfWordJob[]}>('GET',`/document-conversions?project_id=${encodeURIComponent(projectId)}&upload_id=${encodeURIComponent(uploadId)}`).catch(()=>null);
 const job=response?.items.find(j=>j.project_id===projectId&&j.state!=='uploading');if(!job||!current())return;
 offers.set(key,job);if(shown.has(key))return;shown.add(key);
 const dialog=document.createElement('dialog');dialog.className='pdf-word-offer';dialog.setAttribute('aria-labelledby','pdf-word-offer-title');
 dialog.innerHTML=`<h2 id="pdf-word-offer-title">这份 PDF 含有扫描页</h2><p>${esc(job.filename)}</p><p>可先转换为 Word，下载核对后，再上传为项目材料。原文件已保留。</p><div class="pdf-word-actions"><button data-telemetry-id="pdf-word-offer-later" type="button" class="btn secondary" data-later>暂不处理</button><a data-telemetry-id="pdf-word-offer-open" class="btn primary" href="${pdfWordUploadHref(owner,uploadId)}">去转换并带入文件</a></div>`;
 document.body.append(dialog);dialog.addEventListener('close',()=>dialog.remove(),{once:true});dialog.querySelector('[data-later]')!.addEventListener('click',()=>dialog.close());dialog.querySelector('a')!.addEventListener('click',()=>dialog.close());
 if(!current()){dialog.remove();return;}dialog.showModal();
}
/** Local state is private to the signed-in account and contains no file bytes. */
export function clearPdfWordOffers(){offers.clear();shown.clear();document.querySelectorAll('dialog.pdf-word-offer').forEach(d=>d.remove());}
export function notifyScannedPdf(path:string,error:{details:{uploadReason?:string}}){
 if(PDF_WORD_ELECTRONIC_ONLY || error.details.uploadReason!=='scanned_pdf')return;
 const match=path.match(/\/(?:api\/v1\/)?projects\/([^/]+)\/materials\/uploads\/([^/]+)\/(?:bytes|complete)(?:\?|$)/);
 if(match)window.dispatchEvent(new CustomEvent('bondbuddy:scanned-pdf',{detail:{projectId:decodeURIComponent(match[1]),uploadId:decodeURIComponent(match[2])}}));
}
