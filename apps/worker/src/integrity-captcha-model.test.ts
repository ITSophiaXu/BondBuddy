import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createServer} from 'node:http';
import type {AddressInfo} from 'node:net';
import type {PrivateBlobs} from '@bondbuddy/api/data';
import type {StageContext,StageOutcome,codexModelStage} from './run-pipeline.js';
import {saveModelImage,loadModelImage} from './model-image-input.js';
import {IMAGE_CAPABLE_CODEX_MODELS,STATIC_GRAPHIC_CAPTCHA_SITE_IDS,integrityCaptchaRecognizer,integrityCaptchaCallName} from './integrity-captcha-model.js';
import {IntegrityCaptchaInterruption} from './integrity-captcha.js';
import {collectIntegritySite} from './integrity-browser-stage.js';
import {INTEGRITY_SITES} from '@bondbuddy/contracts';

const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aL1sAAAAASUVORK5CYII=','base64');
const image={png,sha256:createHash('sha256').update(png).digest('hex')};
test('image storage is owner/run-scoped and validates bytes on every replay',async()=>{
 const records=new Map<string,Buffer>();
 const blobs={put:async(k:string,b:Buffer)=>{records.set(k,b);},getIfExistsBounded:async(k:string)=>records.get(k)??null} as unknown as PrivateBlobs;
 const scope={owner_user_id:'owner',project_id:'project',id:'run'};
 const ref=await saveModelImage(blobs,scope,image);
 assert.deepEqual(await loadModelImage(blobs,scope,ref),image);
 await assert.rejects(loadModelImage(blobs,{...scope,owner_user_id:'other'},ref));
 await assert.rejects(loadModelImage(blobs,scope,{...ref,byte_size:2*1024*1024}));
 const key=[...records.keys()][0];records.set(key,Buffer.alloc(png.length));
 await assert.rejects(loadModelImage(blobs,scope,ref));
});
test('recognition uses bounded durable slots; old sessions are reconciled and their codes discarded',async()=>{
 const ctx={checkpoint:{},signal:new AbortController().signal} as StageContext;
 const names:string[]=[];let calls=0;
 const model:typeof codexModelStage=options=>({name:options.name,run:async()=>{
  names.push(options.logicalCallId);calls++;ctx.checkpoint[options.name+'_prompt']={snapshot_id:'pinned'};
  assert.equal(options.config instanceof Function&&options.config().web_search,'disabled');
  return {kind:'done',value:{code:calls===1?'A1b2':'C3d4'}};
 }});
 const config=()=>({model_provider:'copilot_enterprise',model_id:'gpt-6-sol',timeout_ms:5000} as ReturnType<typeof import('./codex-adapter.js').loadCodexAdapterConfig>);
 const first=(await integrityCaptchaRecognizer(ctx,'subject','credit-china',{model,config}))!;
 assert.equal(await first(image),'A1b2');
 const restarted=(await integrityCaptchaRecognizer(ctx,'subject','credit-china',{model,config}))!;
 assert.equal(calls,2,'preflight replays the prior durable slot before opening a fresh browser');
 assert.equal(await restarted(image),'C3d4');assert.equal(await restarted(image),null);assert.equal(calls,3);
 assert.deepEqual(names,[integrityCaptchaCallName('subject','credit-china',1),integrityCaptchaCallName('subject','credit-china',1),integrityCaptchaCallName('subject','credit-china',2)]);
 const pause:StageOutcome={kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'};
 const paused:typeof codexModelStage=o=>({name:o.name,run:async()=>pause});
 await assert.rejects(integrityCaptchaRecognizer(ctx,'subject','credit-china',{model:paused,config}),e=>e instanceof IntegrityCaptchaInterruption&&e.outcome===pause);
 const site=INTEGRITY_SITES.find(s=>s.id==='credit-china')!;
 await assert.rejects(collectIntegritySite(async()=>{throw new IntegrityCaptchaInterruption(pause);},site,{name:'合成企业',kind:'company',province:'河南',city:''},ctx.signal),IntegrityCaptchaInterruption);
 assert.equal(await integrityCaptchaRecognizer(ctx,'subject','execution-debtor',{model,config}),undefined);
 const textOnly=(await integrityCaptchaRecognizer({...ctx,checkpoint:{}},'other','credit-china',{model,config:()=>({...config(),model_provider:'deepseek',model_id:'deepseek-v4-pro'}),env:{}}))!;
 assert.equal(textOnly,undefined);assert.equal(calls,3);
});

test('deepseek/deepseek-flash uses canonical durable codexModelStage while unverified models fail closed and sliders/login stay excluded',async()=>{
 const ctx={checkpoint:{},signal:new AbortController().signal} as StageContext;
 const deepseekFlash=()=>({model_provider:'deepseek',model_id:'deepseek-flash',timeout_ms:5000} as ReturnType<typeof import('./codex-adapter.js').loadCodexAdapterConfig>);
 const unverifiedModel=()=>({model_provider:'deepseek',model_id:'deepseek-v4-pro',timeout_ms:5000} as ReturnType<typeof import('./codex-adapter.js').loadCodexAdapterConfig>);
 let modelCalls=0;let fetchCalls=0;
 const model:typeof codexModelStage=o=>({name:o.name,run:async()=>{modelCalls++;return {kind:'done',value:{code:'4R3X'}};}});
 const mockFetch=(async()=>{fetchCalls++;throw Error('should not call network');}) as unknown as typeof globalThis.fetch;

 const allowed=['credit-china','mofcom','customs-credit','industry-credit','execution'];
 for(const siteId of allowed)assert.equal(STATIC_GRAPHIC_CAPTCHA_SITE_IDS.has(siteId),true,siteId);
 for(const blocked of ['csrc','judgments','gsxt','execution-debtor'])assert.equal(STATIC_GRAPHIC_CAPTCHA_SITE_IDS.has(blocked),false,blocked);
 assert.equal(IMAGE_CAPABLE_CODEX_MODELS.has('copilot_enterprise/gpt-6-sol'),true);
 assert.equal(IMAGE_CAPABLE_CODEX_MODELS.has('deepseek/deepseek-flash'),true);

 // deepseek/deepseek-flash uses canonical durable codexModelStage directly (no BB_CAPTCHA_VISION_* needed).
 const flashRec=(await integrityCaptchaRecognizer({...ctx,checkpoint:{}},'subject','mofcom',{model,config:deepseekFlash,env:{},fetch:mockFetch}))!;
 assert.ok(flashRec);
 assert.equal(await flashRec(image),'4R3X');
 assert.equal(await flashRec(image),'4R3X');
 assert.equal(await flashRec(image),null,'2-attempt cap enforced on canonical durable path');
 assert.equal(modelCalls,2);
 assert.equal(fetchCalls,0);

 // Unverified text-only model with no BB_CAPTCHA_VISION_* env vars fails closed with 0 calls.
 for(const siteId of allowed){
  const rec=await integrityCaptchaRecognizer(ctx,'subject',siteId,{model,config:unverifiedModel,env:{},fetch:mockFetch});
  assert.equal(rec,undefined);
 }
 // Partial vision config also fails closed with 0 calls.
 assert.equal(await integrityCaptchaRecognizer(ctx,'subject','mofcom',{model,config:unverifiedModel,env:{BB_CAPTCHA_VISION_API_URL:'http://127.0.0.1:1',BB_CAPTCHA_VISION_MODEL:'qwen-vl'},fetch:mockFetch}),undefined);
 // Slider/login sites stay excluded even for deepseek-flash or configured vision endpoint.
 const visionEnv={BB_CAPTCHA_VISION_API_URL:'http://127.0.0.1:1',BB_CAPTCHA_VISION_API_KEY:'k',BB_CAPTCHA_VISION_MODEL:'qwen-vl'};
 for(const blocked of ['csrc','judgments']){
  assert.equal(await integrityCaptchaRecognizer(ctx,'subject',blocked,{model,config:deepseekFlash,env:{},fetch:mockFetch}),undefined);
  assert.equal(await integrityCaptchaRecognizer(ctx,'subject',blocked,{model,config:unverifiedModel,env:visionEnv,fetch:mockFetch}),undefined);
 }
 assert.equal(modelCalls,2);
 assert.equal(fetchCalls,0);
});

test('optional Responses API vision backend enforces structured JSON schema, 2-attempt cap, and sanitized failure logs',async()=>{
 let serverCalls=0;
 const replies:Array<{status:number;body:unknown}>=[];
 const seenPaths:string[]=[];
 const server=createServer((req,res)=>{
  serverCalls++;
  seenPaths.push(req.url??'');
  let raw='';
  req.on('data',chunk=>{raw+=chunk;});
  req.on('end',()=>{
   const body=JSON.parse(raw) as {model:string;input:Array<{content:Array<{type:string;image_url?:string}>}>;text?:{format?:{type?:string;strict?:boolean}}};
   assert.equal(body.model,'deepseek-flash');
   assert.equal(req.headers.authorization,'Bearer synthetic-secret-vision-key');
   assert.equal(body.text?.format?.type,'json_schema');
   assert.equal(body.text?.format?.strict,true);
   assert.match(body.input[0]?.content[1]?.image_url??'',/^data:image\/png;base64,/);
   const next=replies.shift()??{status:200,body:{output_text:JSON.stringify({code:'4R3X'})}};
   res.statusCode=next.status;
   res.setHeader('Content-Type','application/json');
   res.end(JSON.stringify(next.body));
  });
 });
 await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve));
 const warnings:string[]=[];
 const origWarn=console.warn;
 console.warn=(...args:unknown[])=>{warnings.push(args.map(String).join(' '));};
 try{
  const port=(server.address() as AddressInfo).port;
  const env={
   BB_CAPTCHA_VISION_API_URL:`http://127.0.0.1:${port}/v1`,
   BB_CAPTCHA_VISION_API_KEY:'synthetic-secret-vision-key',
   BB_CAPTCHA_VISION_MODEL:'deepseek-flash',
  };
  const unverifiedModel=()=>({model_provider:'deepseek',model_id:'deepseek-v4-pro',timeout_ms:5000} as ReturnType<typeof import('./codex-adapter.js').loadCodexAdapterConfig>);
  const ctx={checkpoint:{},signal:new AbortController().signal} as StageContext;

  // Valid structured {"code":"4R3X"} recognized, malformed non-JSON rejected as null, 3rd call blocked by 2-attempt cap.
  replies.push(
   {status:200,body:{output_text:JSON.stringify({code:'4R3X'})}},
   {status:200,body:{output_text:'not-json-4R3X'}},
  );
  const rec=(await integrityCaptchaRecognizer(ctx,'subject','mofcom',{config:unverifiedModel,env}))!;
  assert.ok(rec);
  assert.equal(await rec(image),'4R3X');
  assert.equal(await rec(image),null);
  assert.equal(await rec(image),null,'3rd attempt must not invoke vision endpoint');
  assert.equal(serverCalls,2);
  assert.deepEqual(seenPaths,['/v1/responses','/v1/responses']);

  // Oversized (>200KB) and non-image payloads return null with 0 network calls.
  const rec2=(await integrityCaptchaRecognizer(ctx,'subject','customs-credit',{config:unverifiedModel,env}))!;
  const oversized=Buffer.concat([png,Buffer.alloc(200*1024)]);
  assert.equal(await rec2({png:oversized,sha256:createHash('sha256').update(oversized).digest('hex')}),null);
  const nonImage=Buffer.from('not a png or jpeg image payload!!');
  assert.equal(await rec2({png:nonImage,sha256:createHash('sha256').update(nonImage).digest('hex')}),null);
  assert.equal(serverCalls,2);

  // HTTP 500 error returns null without crashing and logs sanitized metadata only.
  replies.push({status:500,body:{error:{code:'server_error'}}});
  assert.equal(await rec2(image),null);
  assert.equal(serverCalls,3);
  assert.equal(warnings.length,2);
  for(const line of warnings){
   const parsed=JSON.parse(line) as {event:string;wire:string;model:string;errorCode:string};
   assert.equal(parsed.event,'integrity_captcha_vision_miss');
   assert.equal(parsed.wire,'responses');
   assert.equal(parsed.model,'deepseek-flash');
   assert.ok(!line.includes('synthetic-secret-vision-key'),'must never leak API key');
   assert.ok(!line.includes('iVBORw0KGgo'),'must never leak image base64');
  }
 }finally{
  console.warn=origWarn;
  await new Promise<void>(resolve=>server.close(()=>resolve()));
 }
});
