import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtemp,rm,writeFile,readFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {qaPdfEvidence,recognizeQaPdfPage,qaRemotePage} from './project-qa-pdf.js';
const hash='a'.repeat(64),version='qa-pdf-ocr-v1';
const reply=(text='Company charter Article 1.',finish='stop')=>({object:'ocr.result',id:'synthetic-ocr',page_count:1,pages:[{index:0,text,finish_reason:finish}],usage:{input_tokens:10,output_tokens:8,total_tokens:18}});
async function fixture(pending=[1]){
 const dir=await mkdtemp(join(tmpdir(),'bb-qa-pdf-')),source=join(dir,'source.pdf'),cache=new Map<string,Buffer>();
 await writeFile(source,'source unchanged');
 let localCalls=0,remoteCalls=0;
 const blobs={put:async(k:string,b:Buffer)=>{cache.set(k,Buffer.from(b));},getIfExistsBounded:async(k:string)=>cache.get(k)??null};
 const python=async(args:string[])=>{
  if(args[0]==='pdf-index')await writeFile(args[2],JSON.stringify({version,page_count:2,pending_pages:pending,snapshot:{version:'project-file-text-v1',sha256:hash,format:'pdf',spans:[{id:'p0',text:'Native evidence',location:'第 2 页 / 文字层',sha256:hash}],warnings:[],coverage:pending.length?'partial':'complete'}}));
  else if(args[0]==='pdf-ocr'){localCalls++;await writeFile(args[3],JSON.stringify({version,page:Number(args[2]),spans:[],needs_fallback:true,warning:'local_ocr_failed'}));}
  else if(args[0]==='pdf-page')await writeFile(args[3],'%PDF synthetic single page');
  else assert.fail(args[0]);
 };
 const fetcher:typeof fetch=async(url,options)=>{
  remoteCalls++;assert.equal(url,'https://api.deepseek.com/v1/tools/ocr');assert.equal(options?.redirect,'error');
  assert.equal((options!.body as FormData).get('purpose'),'rich_layout_recognition');
  assert.equal(await ((options!.body as FormData).get('file') as Blob).text(),'%PDF synthetic single page');
  return new Response(JSON.stringify(reply()));
 };
 return {source,sha256:hash,prefix:'private-owner/run/',blobs,python,fetcher,cache,counts:()=>({localCalls,remoteCalls}),env:{BB_QA_DEEPSEEK_OCR_ENABLED:'1',DEEPSEEK_API_KEY:'synthetic-secret'},clean:()=>rm(dir,{recursive:true,force:true})};
}
test('native pages need no OCR; disabled remote OCR never spends the configured key',async()=>{
 for(const pending of [[],[1]]){const f=await fixture(pending);try{const result=await qaPdfEvidence({...f,env:{...f.env,BB_QA_DEEPSEEK_OCR_ENABLED:'0'}});assert.equal(f.counts().remoteCalls,0);assert.equal(result.spans[0].text,'Native evidence');assert.equal(result.coverage,pending.length?'partial':'complete');if(pending.length)assert.match(result.warnings.join(' '),/无法可靠识别/);}finally{await f.clean();}}
});
test('only failed pages reach OCR; successful results and local work are reused on resume',async()=>{
 const f=await fixture();try{
  const result=await qaPdfEvidence(f);assert.match(result.spans[1].location,/第 1 页.*DeepSeek OCR/);assert.match(result.spans[1].text,/Article 1/);
  assert.deepEqual(await qaPdfEvidence(f),result);assert.deepEqual(f.counts(),{localCalls:1,remoteCalls:1});
  assert.ok([...f.cache.values()].every(b=>!b.includes('synthetic-secret')));
 }finally{await f.clean();}
});
test('HTTP 200 errors and truncated results remain partial and never invent recognized facts',async()=>{
 for(const body of [{error:{code:'gateway_timeout_error'}},reply('Partial words','length')]){
  const f=await fixture();try{let calls=0;const options={...f,fetcher:async()=>{calls++;return new Response(JSON.stringify(body));}};
   const result=await qaPdfEvidence(options);assert.equal(result.coverage,'partial');assert.match(result.warnings.join(' '),/无法可靠识别/);
   await qaPdfEvidence(options);assert.equal(calls,1);
  }finally{await f.clean();}
 }
});
test('interruption after submitting an OCR page does not repeat an ambiguous paid call',async()=>{
 const f=await fixture(),controller=new AbortController();let calls=0;
 try{
  await assert.rejects(qaPdfEvidence({...f,signal:controller.signal,fetcher:async()=>{calls++;controller.abort();throw Error('response lost');}}));
  const result=await qaPdfEvidence({...f,fetcher:async()=>{calls++;return new Response(JSON.stringify(reply()));}});
  assert.equal(calls,1);assert.match(result.warnings.join(' '),/不自动重复提交/);
 }finally{await f.clean();}
});
test('fallback page limit and missing/nonofficial credentials do not trigger extra requests',async()=>{
 const f=await fixture([1,2]);try{
  const result=await qaPdfEvidence({...f,env:{...f.env,BB_QA_DEEPSEEK_OCR_MAX_PAGES:'1'}});
  assert.equal(f.counts().remoteCalls,1);assert.match(result.warnings.join(' '),/第 2 页仍无法/);
 }finally{await f.clean();}
 for(const env of [{BB_QA_DEEPSEEK_OCR_ENABLED:'1'},{BB_QA_DEEPSEEK_OCR_ENABLED:'1',DEEPSEEK_API_KEY:'synthetic-secret',BB_CODEX_BASE_URL:'https://example.invalid'}]){
  const f=await fixture();try{await qaPdfEvidence({...f,env});assert.equal(f.counts().remoteCalls,0);}finally{await f.clean();}
 }
});
test('provider boxes are stripped while exact words, decimals and Markdown table cells remain',()=>{
 const page=qaRemotePage('<｜ref｜>Article 1<｜/ref｜><｜box｜>[[0,0,100,100]]<｜/box｜>\n| Revenue | 125.50 |',9,true);
 assert.deepEqual(page.spans.map(s=>s.text),['Article 1','| Revenue | 125.50 |']);assert.match(page.spans[0].location,/第 9 页/);
});
test('real official synthetic response strips class labels and preserves HTML cell identity',async()=>{
 const fixture=JSON.parse(await readFile(new URL('../test-fixtures/deepseek-ocr-synthetic.json',import.meta.url),'utf8'));
 const result=qaRemotePage(fixture.pages[0].text,1,true);
 assert.equal(result.spans[0].text.trim(),'公司章程（合成测试页）');
 assert.equal(result.spans.filter(s=>s.location.startsWith('表格 ')).length,10);
 assert.ok(result.spans.some(s=>s.text==='0'&&s.location.startsWith('表格 1001 / 行 4 / 列 2 /')));
 assert.ok(result.spans.some(s=>s.text==='-12.30'&&s.location.startsWith('表格 1001 / 行 5 / 列 2 /')));
 assert.ok(result.spans.some(s=>s.text.includes('2026年1月1日至2036年12月31日')));
 assert.ok(result.spans.every(s=>!/^\s*(title|text|table)\s/.test(s.text)&&!/<\/?(?:table|tr|td)>/.test(s.text)));
});
test('HTML merged headers, empty cells, zero and entities retain their distinct coordinates',()=>{
 const result=qaRemotePage('<table><tr><th rowspan="2">项目</th><th colspan="2">金额</th></tr><tr><td>0</td><td></td></tr><tr><td>应收&lt;款</td><td>-12.30</td><td>&#48;</td></tr></table>',5,true);
 assert.ok(result.spans.some(s=>s.text==='项目'&&s.location.includes('合并范围 2×1')));
 assert.ok(result.spans.some(s=>s.text==='0'&&s.location.startsWith('表格 5001 / 行 2 / 列 2 /')));
 assert.ok(result.spans.some(s=>s.text===''&&s.location.startsWith('表格 5001 / 行 2 / 列 3 /')));
 assert.ok(result.spans.some(s=>s.text==='应收<款'));
});
test('a durable lease intent also blocks resend when the object-store intent was never saved',async()=>{
 const f=await fixture();try{const result=await qaPdfEvidence({...f,reserveRemote:async()=>false});assert.equal(f.counts().remoteCalls,0);assert.match(result.warnings.join(' '),/不自动重复提交/);}finally{await f.clean();}
});
test('empty or truncated remote text cannot erase readable local OCR candidates',async()=>{
 for(const receipt of [reply(''),reply('Remote partial','length')]){
  const f=await fixture();try{
   const base=f.python;
   const result=await qaPdfEvidence({...f,python:async args=>{await base(args);if(args[0]==='pdf-ocr')await writeFile(args[3],JSON.stringify({version,page:1,spans:[{id:'local-one',text:'Local readable amount 125.50',location:'第 1 页 / 本地 OCR',sha256:hash}],needs_fallback:true,warning:'local_low_confidence'}));},fetcher:async()=>new Response(JSON.stringify(receipt))});
   assert.ok(result.spans.some(s=>s.text.includes('Local readable amount')));assert.match(result.warnings.join(' '),/无法可靠识别/);
  }finally{await f.clean();}
 }
});
test('the OCR endpoint rejects successful HTTP responses with incomplete schemas',async()=>{
 for(const body of [{...reply(),page_count:2},{...reply(),pages:[{index:1,text:'Wrong page',finish_reason:'stop'}]},reply('', 'unknown')])
  await assert.rejects(recognizeQaPdfPage(Buffer.from('%PDF'),'fake-key',undefined,async()=>new Response(JSON.stringify(body))));
});
