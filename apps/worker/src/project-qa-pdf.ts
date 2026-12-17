import {readFile} from 'node:fs/promises';
import {dirname,join} from 'node:path';
import {createHash} from 'node:crypto';
import {Value} from '@sinclair/typebox/value';
import {ProjectFileTextSchema,ProjectFileSpanSchema,type ProjectFileText} from '@bondbuddy/contracts';
import type {PrivateBlobs} from '@bondbuddy/api/data';

const VERSION='qa-pdf-ocr-v1';
const LIMIT=16*1024*1024;
type Span=ProjectFileText['spans'][number];
type Index={version:string;page_count:number;pending_pages:number[];snapshot:ProjectFileText};
type Page={version:string;page:number;spans:Span[];needs_fallback:boolean;warning:string};
type Options={source:string;sha256:string;prefix:string;blobs:Pick<PrivateBlobs,'put'|'getIfExistsBounded'>;
 python:(args:string[])=>Promise<void>;signal?:AbortSignal;env?:NodeJS.ProcessEnv;fetcher?:typeof fetch;reserveRemote?:(page:number)=>Promise<boolean>};
const sha=(text:string)=>createHash('sha256').update(text).digest('hex');
const validSnapshot=(v:unknown,hash:string):v is ProjectFileText=>Value.Check(ProjectFileTextSchema,v)&&v.sha256===hash&&v.format==='pdf';
function validPage(v:any,page:number):v is Page{return v?.version===VERSION&&v.page===page&&typeof v.needs_fallback==='boolean'&&typeof v.warning==='string'&&Array.isArray(v.spans)&&v.spans.length<=100000&&v.spans.every((s:unknown)=>Value.Check(ProjectFileSpanSchema,s));}
function validIndex(v:any,hash:string):v is Index{return v?.version===VERSION&&Number.isInteger(v.page_count)&&v.page_count>0&&v.page_count<=1000&&validSnapshot(v.snapshot,hash)&&Array.isArray(v.pending_pages)&&v.pending_pages.length<=v.page_count&&new Set(v.pending_pages).size===v.pending_pages.length&&v.pending_pages.every((p:unknown)=>Number.isInteger(p)&&Number(p)>=1&&Number(p)<=v.page_count);}
function validReceipt(value:any){return value&&!value.error&&value.object==='ocr.result'&&value.page_count===1&&Array.isArray(value.pages)&&value.pages.length===1&&value.pages[0].index===0&&typeof value.pages[0].text==='string'&&['stop','length'].includes(value.pages[0].finish_reason);}
function remoteOrLocal(receipt:any,local:Page):Page{
 if(!validReceipt(receipt))throw Error('QA_OCR_CACHE_INVALID');
 const remote=qaRemotePage(receipt.pages[0].text,local.page,receipt.pages[0].finish_reason==='stop');
 if(!remote.spans.length)return local;
 if(remote.needs_fallback){const seen=new Set(remote.spans.map(s=>s.text));remote.spans.push(...local.spans.filter(s=>!seen.has(s.text)));}
 return remote;
}

/** Fixed official endpoint. A model/base-URL override cannot redirect the credential. */
export async function recognizeQaPdfPage(bytes:Buffer,key:string,signal:AbortSignal|undefined,fetcher:typeof fetch=fetch){
 if(!bytes.length||bytes.length>100*1024*1024)throw Error('QA_OCR_INPUT_LIMIT');
 const form=new FormData();form.set('purpose','rich_layout_recognition');form.set('file',new Blob([new Uint8Array(bytes)],{type:'application/pdf'}),'page.pdf');
 const timeout=AbortSignal.timeout(180000);
 const response=await fetcher('https://api.deepseek.com/v1/tools/ocr',{method:'POST',headers:{Authorization:`Bearer ${key}`},body:form,redirect:'error',signal:signal?AbortSignal.any([signal,timeout]):timeout});
 if(!response.ok||!response.body)throw Error('QA_OCR_HTTP_FAILED');
 const reader=response.body.getReader(),chunks:Uint8Array[]=[];let size=0;
 try{while(true){const {value,done}=await reader.read();if(done)break;size+=value.byteLength;if(size>LIMIT)throw Error('QA_OCR_RESPONSE_LIMIT');chunks.push(value);}}
 finally{await reader.cancel().catch(()=>{});}
 const value=JSON.parse(Buffer.concat(chunks).toString('utf8'));
 if(!validReceipt(value))throw Error('QA_OCR_RESPONSE_INVALID');
 return value as {id?:string;object:string;page_count:1;pages:Array<{index:0;text:string;finish_reason:'stop'|'length'}>;usage?:unknown};
}
function ocrHtmlText(html:string):string{
 return html.replace(/<br\s*\/?>/gi,'\n').replace(/<[^>]*>/g,'').replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi,(entity,value:string)=>{
  const known:Record<string,string>={amp:'&',lt:'<',gt:'>',quot:'"',apos:"'",nbsp:' '};
  if(value[0]!=='#')return known[value.toLowerCase()]??entity;
  const code=value[1]?.toLowerCase()==='x'?parseInt(value.slice(2),16):parseInt(value.slice(1),10);
  return code>0&&code<=0x10ffff?String.fromCodePoint(code):entity;
 });
}
export function qaRemotePage(text:string,page:number,complete:boolean):Page{
 // Official refs name layout classes; older fixtures may place actual words
 // inside a ref. Remove known class names without discarding unknown content.
 const classes=new Set(['title','text','table','image','figure','caption','header','footer','page_number','footnote','equation']);
 text=text.replace(/\\n(?=<｜ref｜>)/g,'\n').replace(/<｜box｜>[\s\S]*?<｜\/box｜>/g,'')
  .replace(/<｜ref｜>([\s\S]*?)<｜\/ref｜>/g,(_match,value:string)=>classes.has(value.trim().toLowerCase())?'':value)
  .replace(/<｜(?:det|\/det)｜>/g,'');
 const spans:Span[]=[];let table=0;
 const pageLocation=`第 ${page} 页 / DeepSeek OCR${complete?'':' / 输出截断，待核'}`;
 const add=(value:string,location:string,keepEmpty=false)=>{
  if(keepEmpty&&!value.trim())spans.push({id:`remote-p${page}-r${spans.length}`,text:'',sha256:sha(''),location});
  else for(let start=0;start<value.length;start+=6000){const part=value.slice(start,start+6000);if(part.trim())spans.push({id:`remote-p${page}-r${spans.length}`,text:part,sha256:sha(part),location});}
  if(spans.length>100000)throw Error('QA_OCR_RESULT_LIMIT');
 };
 for(const part of text.split(/(<table\b[^>]*>[\s\S]*?<\/table\s*>)/gi)){
  if(/^<table\b/i.test(part)){
   const rows=[...part.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr\s*>/gi)];
   if(!rows.length){add(part,pageLocation);continue;}
   table++;const occupied=new Map<number,number>();
   rows.forEach((row,index)=>{
    const rowNumber=index+1;let column=1;
    for(const cell of row[1].matchAll(/<t[dh]\b([^>]*)>([\s\S]*?)<\/t[dh]\s*>/gi)){
     while((occupied.get(column)??0)>=rowNumber)column++;
     const attrs=Object.fromEntries([...cell[1].matchAll(/\b(rowspan|colspan)\s*=\s*['"]?(\d+)/gi)].map(m=>[m[1].toLowerCase(),Math.max(1,Math.min(1000,Number(m[2])))]));
     const rowSpan=attrs.rowspan??1,columnSpan=attrs.colspan??1;
     add(ocrHtmlText(cell[2]),`表格 ${page*1000+table} / 行 ${rowNumber} / 列 ${column} / 合并范围 ${rowSpan}×${columnSpan} / ${pageLocation}`,true);
     for(let c=column;c<column+columnSpan;c++)occupied.set(c,rowNumber+rowSpan-1);
     column+=columnSpan;
    }
   });
  }else{
   let inTable=false,row=0;
   for(const line of part.split(/\r?\n/)){
    const tableLine=/^\s*\|.*\|\s*$/.test(line);
    if(tableLine){if(!inTable){table++;row=0;}row++;}else inTable=false;
    add(line,(tableLine?`表格 ${page*1000+table} / 行 ${row} / 列 1 / `:'')+pageLocation);
    inTable=tableLine;
   }
  }
 }
 return {version:VERSION,page,spans,needs_fallback:!complete||!spans.some(s=>s.text.trim()),warning:complete?'ocr_requires_review':'remote_incomplete'};
}

/** Resume from private, source-hash-bound page receipts; never silently repeat a paid request. */
export async function qaPdfEvidence(o:Options):Promise<ProjectFileText>{
 const env=o.env??process.env,enabled=env.BB_QA_DEEPSEEK_OCR_ENABLED==='1';
 const maxPages=Number(env.BB_QA_DEEPSEEK_OCR_MAX_PAGES??20);
 if(!Number.isInteger(maxPages)||maxPages<0||maxPages>1000)throw Error('QA_OCR_CONFIG_INVALID');
 const root=`${o.prefix}${VERSION}/${o.sha256}/`;
 const read=async(name:string)=>{const bytes=await o.blobs.getIfExistsBounded(root+name,LIMIT);return bytes?JSON.parse(bytes.toString('utf8')):null;};
 const save=async(name:string,value:unknown)=>{const bytes=Buffer.from(JSON.stringify(value));if(bytes.length>LIMIT)throw Error('QA_OCR_CACHE_LIMIT');await o.blobs.put(root+name,bytes,'application/json');const check=await o.blobs.getIfExistsBounded(root+name,LIMIT);if(!check?.equals(bytes))throw Error('QA_OCR_CACHE_VERIFY_FAILED');};
 const finalName=`result-${enabled?maxPages:0}.json`,saved=await read(finalName);
 if(saved){if(!validSnapshot(saved,o.sha256))throw Error('QA_OCR_CACHE_INVALID');return saved;}
 let index=await read('index.json');
 if(!index){const path=join(dirname(o.source),'pdf-index.json');await o.python(['pdf-index',o.source,path]);index=JSON.parse(await readFile(path,'utf8'));if(!validIndex(index,o.sha256))throw Error('QA_OCR_INDEX_INVALID');await save('index.json',index);}
 if(!validIndex(index,o.sha256))throw Error('QA_OCR_INDEX_INVALID');
 const result:ProjectFileText=structuredClone(index.snapshot),unreadable:number[]=[],remotePending:number[]=[],remotePages:number[]=[];
 let attempts=0;
 for(const page of index.pending_pages){
  o.signal?.throwIfAborted();
  let local=await read(`local-${page}.json`);
  if(!local){
   const path=join(dirname(o.source),'pdf-local.json');
   try{await o.python(['pdf-ocr',o.source,String(page),path]);local=JSON.parse(await readFile(path,'utf8'));if(!validPage(local,page))throw Error('QA_OCR_PAGE_INVALID');}
   catch{o.signal?.throwIfAborted();local={version:VERSION,page,spans:[],needs_fallback:true,warning:'local_ocr_failed'};}
   await save(`local-${page}.json`,local);
  }
  if(!validPage(local,page))throw Error('QA_OCR_CACHE_INVALID');
  let selected:Page=local;
  if(local.needs_fallback&&enabled&&++attempts<=maxPages){
   const receipt=await read(`remote-${page}.json`),intent=await read(`intent-${page}.json`);
   if(receipt){selected=remoteOrLocal(receipt,local);remotePages.push(page);}
   else if(intent){remotePending.push(page);}
   else {
    // Reuse only an official DeepSeek environment credential. No key is placed
    // in the workspace, command arguments, cache, checkpoint or public warnings.
    const key=env[env.BB_CODEX_CREDENTIAL_ENV||'DEEPSEEK_API_KEY'];
    let official=false;try{official=(env.BB_CODEX_PROVIDER??'deepseek')==='deepseek'&&new URL(env.BB_CODEX_BASE_URL??'https://api.deepseek.com').origin==='https://api.deepseek.com';}catch{}
    if(key&&official){
     await o.signal?.throwIfAborted();
     const path=join(dirname(o.source),'pdf-remote-page.pdf');await o.python(['pdf-page',o.source,String(page),path]);
     const bytes=await readFile(path);
     if(o.reserveRemote&&!await o.reserveRemote(page)){remotePending.push(page);if(local.spans.length)result.spans.push(...local.spans);unreadable.push(page);continue;}
     await save(`intent-${page}.json`,{version:VERSION,page,source_sha256:o.sha256,request_sha256:createHash('sha256').update(bytes).digest('hex'),status:'submitted'});
     try{
      const receipt=await recognizeQaPdfPage(bytes,key,o.signal,o.fetcher);
      await save(`remote-${page}.json`,receipt);
      selected=remoteOrLocal(receipt,local);remotePages.push(page);
     }catch{
      o.signal?.throwIfAborted();
      // Even HTTP 200 can contain an error. Keep local evidence and a durable
      // intent so a lost/failed response cannot trigger automatic paid retries.
      remotePending.push(page);
     }
    }
   }
  }
  if(selected.spans.length)result.spans.push(...selected.spans);
  if(selected.needs_fallback)unreadable.push(page);
 }
 if(index.pending_pages.length){result.coverage='partial';result.warnings.push(`第 ${index.pending_pages.join('、')} 页使用扫描页识别；OCR 文字及金额、日期、单位、表格对应关系需核对，不作为已核实事实。`);}
 if(unreadable.length)result.warnings.push(`第 ${unreadable.join('、')} 页仍无法可靠识别；可读内容已保留，请补充清晰原件或对应文字，不代表原件未披露。`);
 if(remotePages.length)result.warnings.push(`第 ${remotePages.join('、')} 页使用 DeepSeek OCR；请对照原页核验。`);
 if(remotePending.length)result.warnings.push(`第 ${remotePending.join('、')} 页的 DeepSeek OCR 调用未取得可确认的完整结果，已保留调用记录，不自动重复提交。`);
 if(!validSnapshot(result,o.sha256))throw Error('QA_OCR_RESULT_LIMIT');
 await save(finalName,result);return result;
}
