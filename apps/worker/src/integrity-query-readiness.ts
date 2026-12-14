import type {BrowserContext,Frame,Request,Response} from 'playwright';
import type {IntegritySite} from '@bondbuddy/contracts';
import {integrityBrowserUrlAllowed} from './integrity-browser-network.js';

// Production durations are independent of the overall deadline. A short deadline
// must time out, never shorten the evidence requirements to make a zero pass.
export const INTEGRITY_RESULT_STABLE_MS=2000;
export const INTEGRITY_ZERO_CONFIRM_MS=5000;
const MAX_RESPONSE_BYTES=2_000_000;
const telemetry=/(?:^|\/)(?:analytics|telemetry|beacon|collect|tracking|track|statistics|visit|recommend|suggest|autocomplete|website-guess|hotword|rankword|auxiliary|group_count|findcateguess)(?:\/|$)/i;
const auxiliaryMedia=/(?:^|\/)(?:image|img|photo|video|media)(?:\/|$)/i;
const EXPLICIT_ZERO_SENTENCE=/未(?:检索|查询|搜索)到.{0,30}(?:结果|信息|记录|内容)|未能搜到您想要的内容|(?:没有|均?未)找到.{0,30}(?:结果|信息|记录|内容)|您搜索的内容不存在|无(?:搜索|查询|检索|相关)结果|无(?:匹配|相关|符合条件)的?(?:搜索|查询|检索)?结果|no results found/i;
const SHELL_ZERO_HINT=/未(?:检索|查询|搜索)到.{0,30}(?:结果|信息|记录|内容)|未能搜到您想要的内容|(?:没有|均?未)找到.{0,30}(?:结果|信息|记录|内容)|您搜索的内容不存在|无(?:搜索|查询|检索|相关)结果|无(?:匹配|相关|符合条件)的?(?:搜索|查询|检索)?结果|没有(?:相关)?数据|暂无(?:相关)?(?:数据|记录|信息|内容)|(?:共\s*(?:有|约|找到|检索到|查询到|搜索到)?|符合条件的有)\s*0\s*(?:条|个|项|篇)|(?:找到(?:相关[\u4e00-\u9fa5]{0,4})?约?|相关结果|结果数)[：:\s]*0\s*(?:条|个|项|篇)|(?:搜索|全部)结果\s*[（(]\s*0\s*[）)]|no results found/i;
export function integrityRequestCarriesQuery(request:Request,site:IntegritySite,query:string):boolean{
 try{
  if(!['document','xhr','fetch'].includes(request.resourceType())||!integrityBrowserUrlAllowed(site,request.url()))return false;
  if(telemetry.test(new URL(request.url()).pathname))return false;
  let body=request.postData()??'';try{body=JSON.stringify(JSON.parse(body));}catch{/* Form data. */}
  const normalized=decodeURIComponent((request.url()+' '+body).replace(/\+/g,' ')).replace(/\s+/g,' ');
  return normalized.includes(query.replace(/\s+/g,' ').trim());
 }catch{return false;}
}

const ZERO_MESSAGE=/未(?:检索|查询|搜索)到.{0,30}(?:结果|信息|记录|内容)|未能搜到您想要的内容|没有找到.{0,30}(?:结果|信息|记录|内容)|您搜索的内容不存在|无(?:搜索|查询|检索|相关)结果|暂无(?:相关)?(?:数据|记录|信息)|no results found/i;
const TOTAL_KEYS=['total','totalCount','total_count','totalHits','numFound','recordsTotal','totalSearch','totalRecord','totalRow','totalNum','hitCount'];
const ARRAY_KEYS=['list','rows','records','items','results','content','dataList','resultList','lists','dataResults','searchResult'];
const RESULT_CONTAINER=/(?:data|result|page|pagination|response|search|hits|documents|vos)/i;
const NON_RESULT_CONTAINER=/(?:hot|recommend|suggest|popular|recent|param|query|request|filter|facet|setting|config|menu|nav|sidebar|related|interest|classification|qtObj)/i;

/** Only explicit totals/result arrays/zero messages are evidence; an empty object or HTTP 200 is not zero. */
export function integrityResponseCount(value:unknown):{count?:number;invalid?:boolean}{
 if(Array.isArray(value))return {count:value.length};
 if(!value||typeof value!=='object')return {};
 const root=value as Record<string,unknown>;
 if(root.success===false||root.ok===false||root.error&&root.error!=='0'||typeof root.code==='number'&&root.code>=400)return {invalid:true};
 const counts:number[]=[],lengths:number[]=[];
 let explicitEmptySearchResult=false;
 const visit=(object:Record<string,unknown>,depth:number)=>{
  for(const key of TOTAL_KEYS){
   const raw=object[key],n=typeof raw==='number'?raw:typeof raw==='string'&&/^\d+$/.test(raw)?Number(raw):undefined;
   if(n!==undefined&&Number.isSafeInteger(n)&&n>=0)counts.push(n);
  }
  for(const key of ARRAY_KEYS)if(Array.isArray(object[key]))lengths.push(object[key].length);
  if('searchResult' in object){
   const sr=object.searchResult;
   if(sr===null)explicitEmptySearchResult=true;
   else if(sr&&typeof sr==='object'&&!Array.isArray(sr)){
    const entries=Object.entries(sr as Record<string,unknown>);
    if(!entries.length||entries.every(([k,v])=>k==='result'&&(v===''||v===null)))explicitEmptySearchResult=true;
   }
  }
  if(depth<4)for(const [key,child]of Object.entries(object)){
   if(NON_RESULT_CONTAINER.test(key)||!RESULT_CONTAINER.test(key))continue;
   if(child&&typeof child==='object'&&!Array.isArray(child))visit(child as Record<string,unknown>,depth+1);
  }
 };
 visit(root,0);
 if(counts.length){
  const hasZero=counts.includes(0),hasPos=counts.some(n=>n>0);
  if(hasZero&&(hasPos||lengths.some(n=>n>0)))return {invalid:true};
  return {count:hasZero?0:Math.max(...counts)};
 }
 if(lengths.length&&lengths.every(n=>n===lengths[0]))return {count:lengths[0]};
 if(explicitEmptySearchResult)return {count:0};
 const message=typeof root.msg==='string'?root.msg:typeof root.message==='string'?root.message:'';
 if(message&&ZERO_MESSAGE.test(message))return {count:0};
 return {};
}

type ObservedRequest={request:Request;frame?:Frame;document:string;key:string;navigation:boolean;carries:boolean;pending:boolean;ok:boolean;finishedAt:number;count?:number;jsonUnknown?:boolean;invalid?:boolean;requiresData?:boolean;serverRenderedQuery?:boolean;htmlHasZero?:boolean;status?:number;error?:string};
/** Query-scoped network evidence, kept alive through the final screenshot check. */
export function observeIntegrityQuery(context:BrowserContext,site:IntegritySite,query:string){
 const records=new Map<Request,ObservedRequest>(),queryDocuments=new Map<Frame,string>();
 let revision=0,closed=false;
 const startedAt=Date.now();
 const started=(request:Request)=>{
  try{
   const type=request.resourceType();if(!['document','xhr','fetch'].includes(type)||!integrityBrowserUrlAllowed(site,request.url())||telemetry.test(new URL(request.url()).pathname))return;
   const navigation=type==='document'&&request.isNavigationRequest();
   let frame:Frame|undefined;try{frame=request.frame();}catch{if(!navigation)return;}
   const prior=request.redirectedFrom(),redirect=prior?records.get(prior):undefined;
   const carries=integrityRequestCarriesQuery(request,site,query);
   // Popup navigation can precede its Frame object. Keep the request pending and
   // bind it only to the exact document once the browser exposes that frame.
   if(frame&&!queryDocuments.has(frame)){
    const opened=[...records.values()].find(r=>r.navigation&&r.document===frame!.url()&&(!r.frame||r.frame===frame));
    if(opened){opened.frame=frame;queryDocuments.set(frame,opened.document);}
   }
   // Token/cookie based result APIs need not repeat the name. Associate them only
   // with a document that was itself opened by this query, never the homepage feed.
   if(!carries&&!redirect&&!(type!=='document'&&frame&&queryDocuments.get(frame)===frame.url()))return;
   if(redirect){records.delete(redirect.request);}
   if(navigation&&frame)queryDocuments.set(frame,request.url());
   else if(carries&&frame)queryDocuments.set(frame,frame.url());
   records.set(request,{request,frame,document:navigation?request.url():frame!.url(),key:request.method()+' '+request.url()+' '+(request.postData()??''),navigation,carries:carries||!!redirect?.carries,pending:true,ok:false,finishedAt:0});
   revision++;
  }catch{/* Detached frames are not visible evidence. */}
 };
 const response=(response:Response)=>{
  const record=records.get(response.request());if(record){record.ok=response.ok();record.status=response.status();}
 };
 const finished=async(request:Request)=>{
  const record=records.get(request);if(!record)return;
  try{
   const response=await request.response();
   record.ok=!!response?.ok();
   record.status=response?.status();
   if(record.ok&&response&&record.navigation){
    // A scripted search shell's initial zero is not server-rendered evidence.
    // Wait for data even when initialization schedules the first API call later.
    // Scripted sites without recognizable data remain unverified, not zero.
    record.requiresData=true;
    if(Number(response.headers()['content-length']??0)<=MAX_RESPONSE_BYTES){
     const body=await response.body();
     if(body.length<=MAX_RESPONSE_BYTES){
      const source=body.toString('utf8').replace(/<!--[^]*?-->/g,'').replace(/<script\b[^>]*type\s*=\s*["']application\/(?:ld\+)?json["'][^>]*>[^]*?<\/script\s*>/gi,'').replace(/<script\s*>\s*<\/script\s*>/gi,'');
      const hasScript=/<script\b|<iframe\b|\bonload\s*=/i.test(source);
      const hasAsyncSearchScript=/<script\b[^>]*>[^]*?\b(?:fetch|XMLHttpRequest|axios|\$\.ajax|\$\.get|\$\.post|setTimeout)\b[^]*?<\/script\s*>/i.test(source)||/<iframe\b/i.test(source);
      const markupOnly=source
       .replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi,'')
       .replace(/<style\b[^>]*>[\s\S]*?<\/style\s*>/gi,'')
       .replace(/<template\b[^>]*>[\s\S]*?<\/template\s*>/gi,'')
       .replace(/<([a-z0-9]+)\b[^>]*(?:\bhidden\b|style\s*=\s*["'][^"']*display\s*:\s*none)[^>]*>[\s\S]*?<\/\1\s*>/gi,'');
      // A server-rendered HTML search result either echoes the submitted query in
      // its raw HTTP response body, or carries the query in the navigation request
      // and renders an explicit zero-result sentence without inline async fetch/timer scripts.
      record.serverRenderedQuery=record.carries&&(source.includes(query)||(!hasAsyncSearchScript&&EXPLICIT_ZERO_SENTENCE.test(markupOnly)));
      record.htmlHasZero=SHELL_ZERO_HINT.test(markupOnly);
      record.requiresData=hasScript&&!record.serverRenderedQuery;
     }
    }
   }else if(record.ok&&response){
    const headers=response.headers(),type=headers['content-type']??'';
    if(/json/i.test(type)){
     record.jsonUnknown=true;
     if(Number(headers['content-length']??0)<=MAX_RESPONSE_BYTES){
      const body=await response.body();
      if(body.length<=MAX_RESPONSE_BYTES){const parsed=integrityResponseCount(JSON.parse(body.toString('utf8')));Object.assign(record,parsed);record.jsonUnknown=parsed.count===undefined;}
     }
    }
   }
  }catch{record.invalid=true;}
  finally{if(!closed){record.pending=false;record.finishedAt=Date.now();revision++;}}
 };
 const failed=(request:Request)=>{const record=records.get(request);if(record){record.pending=false;record.ok=false;record.error=request.failure()?.errorText.match(/net::[A-Z_]+/)?.[0];record.finishedAt=Date.now();revision++;}};
 context.on('request',started);context.on('response',response);context.on('requestfinished',finished);context.on('requestfailed',failed);
 return {
  startedAt,
  snapshot(frames:Frame[]){
   // A later response cannot hide another result API's failure. Only a new
   // identical request in the same document can replace its outcome. Different
   // query/body parameters may select different datasets at the same endpoint.
   const stripHash=(u:string)=>{const i=u.indexOf('#');return i===-1?u:u.slice(0,i);};
   const latest=new Map<string,ObservedRequest>();
   for(const r of records.values())if(r.navigation&&(!r.frame||(!frames.includes(r.frame)&&stripHash(r.frame.url())!==stripHash(r.document)))){const matches=frames.filter(f=>stripHash(f.url())===stripHash(r.document));if(matches.length===1){r.frame=matches[0];queryDocuments.set(r.frame,r.document);}}
   const active=[...records.values()].filter((r):r is ObservedRequest&{frame:Frame}=>!!r.frame&&frames.includes(r.frame)&&stripHash(r.frame.url())===stripHash(r.document));
   for(const r of active)latest.set(frames.indexOf(r.frame)+' '+r.key,r);
   const current=[...latest.values()],data=current.filter(r=>!r.navigation),pending=active.some(r=>r.pending);
   const endpoint=(r:ObservedRequest)=>{try{const u=new URL(r.request.url());return u.origin+u.pathname;}catch{return '';}};
   const isAuxMedia=(r:ObservedRequest)=>{try{return auxiliaryMedia.test(new URL(r.request.url()).pathname);}catch{return false;}};
   const queryEndpoints=new Set(data.filter(r=>r.carries).map(endpoint));
   const serverRenderedFrames=new Set(current.filter(r=>r.navigation&&!r.pending&&r.ok&&r.serverRenderedQuery).map(r=>r.frame));
   let evidenceData=queryEndpoints.size?data.filter(r=>r.carries||queryEndpoints.has(endpoint(r))):serverRenderedFrames.size?data.filter(r=>serverRenderedFrames.has(r.frame)):data;
   // Secondary media-tab endpoints (such as /api/search/image) must never override
   // or poison primary document search endpoints when any non-media query ran.
   if(evidenceData.some(r=>!isAuxMedia(r)))evidenceData=evidenceData.filter(r=>!isAuxMedia(r));
   const failure=current.find(r=>!r.pending&&!r.ok&&!(isAuxMedia(r)&&evidenceData.some(e=>!e.pending&&e.ok&&!e.invalid)));
   const failed=!!failure;
   const success=current.some(r=>!r.pending&&r.ok);
   const finishedAt=Math.max(0,...current.map(r=>r.finishedAt));
   const navHasPlaceholderZero=current.some(r=>r.navigation&&r.htmlHasZero);
   const dynamicZeroAllowed=evidenceData.length>0&&!navHasPlaceholderZero&&evidenceData.some(r=>!r.pending&&r.ok)&&!evidenceData.some(r=>r.invalid||r.count!==undefined&&r.count!==0);
   return {revision,pending,failed,httpStatus:failure?.status,error:failure?.error,ready:success&&!pending&&!failed,finishedAt,
    freshDocument:current.some(r=>r.navigation&&!r.pending&&r.ok),
    serverRenderedQuery:serverRenderedFrames.size>0,
    explicitZero:evidenceData.length>0&&evidenceData.every(r=>r.count===0&&!r.invalid),
    countConflict:evidenceData.some(r=>r.invalid),
    zeroAllowed:dynamicZeroAllowed||!(current.some(r=>r.navigation&&r.requiresData)&&!evidenceData.length&&!serverRenderedFrames.size)&&!evidenceData.some(r=>r.invalid||r.jsonUnknown||r.count!==undefined&&r.count!==0),
    positiveAllowed:!evidenceData.some(r=>r.invalid)&&(!evidenceData.length||!evidenceData.every(r=>r.count===0)),
   };
  },
  close(){closed=true;context.off('request',started);context.off('response',response);context.off('requestfinished',finished);context.off('requestfailed',failed);},
 };
}
