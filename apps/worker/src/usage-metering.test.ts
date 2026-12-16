import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer,request} from 'node:http';
import type {AddressInfo} from 'node:net';
import {gzipSync,brotliCompressSync} from 'node:zlib';
import {ModelGatewayResponseMeter,startModelGateway,type ModelGatewayRecord} from './model-gateway.js';
const usage={prompt_tokens:100,prompt_cache_hit_tokens:80,completion_tokens:10,completion_tokens_details:{reasoning_tokens:3},total_tokens:110};
test('compressed usage normalizes DeepSeek fields without changing wire bytes',()=>{
 for(const [encoding,compress] of [['gzip',gzipSync],['br',brotliCompressSync]] as const){
  const bytes=compress(Buffer.from(JSON.stringify({object:'chat.completion',usage}))),meter=new ModelGatewayResponseMeter(200,{'content-type':'application/json','content-encoding':encoding});
  for(const byte of bytes)meter.push(Buffer.from([byte]));
  const r=meter.finish();assert.equal(r.parse,'ok');assert.equal(r.bytes,bytes.length);
  assert.deepEqual(r.usage,{input_tokens:100,cached_input_tokens:80,output_tokens:10,reasoning_tokens:3,total_tokens:110});
 }
 const bad=new ModelGatewayResponseMeter(200,{'content-type':'application/json','content-encoding':'gzip'});bad.push(Buffer.from('truncated'));assert.equal(bad.finish().usage,null);
});
test('compressed SSE takes last cumulative usage; incomplete streams are not invented',()=>{
 const sse=[{type:'response.created',response:{usage:{input_tokens:1}}},{type:'response.completed',response:{id:'r',usage:{input_tokens:100,input_tokens_details:{cached_tokens:50},output_tokens:10}}}].map(v=>'data: '+JSON.stringify(v)+'\n\n').join('');
 const meter=new ModelGatewayResponseMeter(200,{'content-type':'text/event-stream','content-encoding':'gzip'});meter.push(gzipSync(sse));const r=meter.finish();assert.equal(r.usage?.input_tokens,100);assert.equal(r.usage?.output_tokens,10);
 const missing=new ModelGatewayResponseMeter(200,{'content-type':'text/event-stream'});missing.push(Buffer.from('data: {"type":"response.created"}\n\n'));const absent=missing.finish();assert.equal(absent.usage,null);assert.equal(absent.parse,'incomplete');
});
test('blocking admission rejects before any upstream bytes, and allowed requests retain dispatch evidence',async()=>{
 let calls=0,admit=false;const upstream=createServer((req,res)=>{calls++;req.resume();res.end(JSON.stringify({object:'chat.completion',usage}));});
 await new Promise<void>(resolve=>upstream.listen(0,'127.0.0.1',resolve));const records:ModelGatewayRecord[]=[];
 const gateway=await startModelGateway({upstreamBaseUrl:'http://127.0.0.1:'+(upstream.address() as AddressInfo).port,beforeDispatch:async()=>{if(!admit)throw Error('budget');},onRecord:r=>records.push(r)});
 const post=()=>new Promise<number>((resolve,reject)=>{const req=request(gateway.baseUrl+'/responses',{method:'POST'},res=>{res.resume();res.on('end',()=>resolve(res.statusCode!));});req.on('error',reject);req.end('{"model":"synthetic","input":[]}');});
 try{assert.equal(await post(),402);assert.equal(calls,0);assert.equal(records[0].upstream_attempted,false);admit=true;assert.equal(await post(),200);assert.equal(calls,1);assert.ok(records[1].dispatched_at);assert.equal(records[1].upstream_attempted,true);}finally{await gateway.close();await new Promise<void>(resolve=>upstream.close(()=>resolve()));}
});

test('client disconnect after admission still emits a receipt before task terminal',async()=>{
 let dispatched=0,admitted!:()=>void,release!:()=>void;const ready=new Promise<void>(r=>{admitted=r;}),wait=new Promise<void>(r=>{release=r;});
 const upstream=createServer((req,res)=>{dispatched++;req.resume();res.end('{}');});await new Promise<void>(resolve=>upstream.listen(0,'127.0.0.1',resolve));const records:ModelGatewayRecord[]=[];
 const gateway=await startModelGateway({upstreamBaseUrl:'http://127.0.0.1:'+(upstream.address() as AddressInfo).port,beforeDispatch:async()=>{admitted();await wait;},onRecord:r=>records.push(r)});
 try{const req=request(gateway.baseUrl+'/responses',{method:'POST'});req.on('error',()=>{});req.end('{"model":"synthetic","input":[]}');await ready;req.destroy();await new Promise(resolve=>setTimeout(resolve,50));release();await new Promise(resolve=>setTimeout(resolve,50));assert.equal(dispatched,0);assert.equal(records.length,1);assert.equal(records[0].outcome,'client_closed');assert.equal(records[0].upstream_attempted,false);}finally{release();await gateway.close();await new Promise<void>(resolve=>upstream.close(()=>resolve()));}
});
