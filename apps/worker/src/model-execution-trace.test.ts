import test from 'node:test';
import assert from 'node:assert/strict';
import {projectExecutionEvent} from './model-execution-trace.js';
import {createExecutionEvidenceWriter} from './execution-evidence-writer.js';
import {analyzeModelRequest,ModelGatewayResponseMeter,classifyGatewayRequest} from './model-gateway.js';
import {loadCodexAdapterConfig,codexConfigOverrides} from './codex-adapter.js';

test('command trace retains references and fingerprints without script/output content',()=>{
 const e=projectExecutionEvent({type:'item.completed',item:{id:'item_1',type:'command_execution',command:`python3 - <<'PY'\nsecret='private-secret'\nopen('input.json').read();open('/app/python/docx.py').read()\nPY`,exit_code:1,status:'failed',aggregated_output:'private-material-body FileNotFoundError'}},1,2)!;
 assert.equal(e.preceding_request_seq,2);assert.equal(e.payload.output_bytes,Buffer.byteLength('private-material-body FileNotFoundError'));
 assert.match(String(e.payload.command_sha256),/^[a-f0-9]{64}$/);assert.deepEqual(e.payload.error_codes,['FileNotFoundError']);
 assert.ok((e.payload.targets as string[]).includes('/app/python/docx.py'));assert.doesNotMatch(JSON.stringify(e),/private-secret|private-material-body|open\(/);
 assert.equal(projectExecutionEvent({type:'item.completed',item:{id:'thought',type:'reasoning',text:'private-thought'}},2,null),null);
 const chinese=projectExecutionEvent({type:'item.completed',item:{id:'cn',type:'command_execution',command:'cat scratch/财务映射.json',exit_code:0}},3,2)!;
 assert.deepEqual(chinese.payload.targets,['scratch/财务映射.json']);
 const file=projectExecutionEvent({type:'item.completed',item:{id:'cf',type:'file_change',changes:[{path:'scratch/财务映射.json'}]}},4,2)!;
 assert.deepEqual(file.payload.paths,['scratch/财务映射.json']);
});
test('checkpoint failure and explicit progress are distinct from verified business completion',()=>{
 const e=projectExecutionEvent({type:'item.completed',item:{id:'i',type:'mcp_tool_call',server:'bb_continuation',tool:'checkpoint',status:'failed',result:{content:[{type:'text',text:'CONTINUATION_PATH_UNSAFE private-body'}]}}},1,3)!;
 assert.deepEqual(e.payload.error_codes,['CONTINUATION_PATH_UNSAFE']);assert.doesNotMatch(JSON.stringify(e),/private-body/);
 const p=projectExecutionEvent({type:'item.completed',item:{id:'p',type:'agent_message',text:'BB_PROGRESS:write_document | private sentence'}},2,3)!;
 assert.equal(p.payload.stage_basis,'model_reported');assert.doesNotMatch(JSON.stringify(p),/private sentence/);
});
test('transient write failure retries the same row and never disables later rows',async()=>{
 const saved:number[]=[],failures:number[]=[];let first=true;
 const q=createExecutionEvidenceWriter((_k,n)=>failures.push(n),{retryDelays:[0]});
 q.enqueue('request',1,async()=>{if(first){first=false;throw Object.assign(Error('private'),{code:'08006'});}saved.push(1);});
 q.enqueue('request',2,async()=>{saved.push(2);});await q.drain();assert.deepEqual(saved,[1,2]);assert.deepEqual(failures,[]);
});
test('permanent write failure is explicit and bounded, later records still get a write attempt',async()=>{
 const saved:number[]=[],failures:number[]=[];const q=createExecutionEvidenceWriter((_k,n)=>failures.push(n),{retryDelays:[0]});
 let attempts=0;q.enqueue('operation',1,async()=>{attempts++;throw Error('private');});q.enqueue('operation',2,async()=>{saved.push(2);});
 await q.drain();assert.equal(attempts,2);assert.deepEqual(failures,[1]);assert.deepEqual(saved,[2]);
});
test('reasoning presence and fingerprints survive ordinary terminal responses without content',()=>{
 const item={type:'reasoning',id:'rs-1',encrypted_content:'private-opaque-data'};
 const m=new ModelGatewayResponseMeter(200,{'content-type':'application/json'});m.push(Buffer.from(JSON.stringify({object:'response',id:'r-1',status:'completed',output:[item,{type:'function_call'}]})));
 const response=m.finish(),request=analyzeModelRequest(Buffer.from(JSON.stringify({input:[item],tools:[{type:'function'}]})));
 assert.equal(response.output_item_counts?.reasoning,1);assert.deepEqual(response.reasoning_fingerprints,request.reasoning_fingerprints);
 assert.doesNotMatch(JSON.stringify({response,request}),/private-opaque-data/);
 assert.equal(classifyGatewayRequest({path:'/responses',request:analyzeModelRequest(Buffer.from('{"tools":[],"input":[]}')),task_profile:'file'}),'compaction');
 assert.equal(classifyGatewayRequest({path:'/responses',request:analyzeModelRequest(Buffer.from('{"tools":[],"input":[]}')),task_profile:'other'}),'unknown');
});
test('completed stream item counts are retained when the terminal snapshot omits output',()=>{
 const m=new ModelGatewayResponseMeter(200,{'content-type':'text/event-stream'});
 for(const e of [{type:'response.output_item.done',item:{id:'rs1',type:'reasoning',encrypted_content:'private'}},{type:'response.completed',response:{id:'r',status:'completed'}}])m.push(Buffer.from('data: '+JSON.stringify(e)+'\n\n'));
 const r=m.finish();assert.equal(r.output_item_counts?.reasoning,1);assert.equal(r.output_item_counts_source,'stream_item_done');assert.doesNotMatch(JSON.stringify(r),/private/);
});
test('400k compaction intervention changes file auto-compaction only',()=>{
 const a=loadCodexAdapterConfig({}),b=loadCodexAdapterConfig({BB_CODEX_FILE_AUTO_COMPACT_TOKEN_LIMIT:'400000'});
 assert.equal(a.file_auto_compact_token_limit,128000);assert.equal(b.file_auto_compact_token_limit,400000);
 assert.ok(codexConfigOverrides(b,true).includes('model_auto_compact_token_limit=400000'));
 assert.deepEqual(codexConfigOverrides(a,false),codexConfigOverrides(b,false));
 for(const x of ['0','-1','900001','abc'])assert.throws(()=>loadCodexAdapterConfig({BB_CODEX_FILE_AUTO_COMPACT_TOKEN_LIMIT:x}));
});


test('reasoning carryover matches item.done ciphertext when terminal reencrypts and CLI strips envelope',()=>{
 const m=new ModelGatewayResponseMeter(200,{'content-type':'text/event-stream'});
 for(const e of [{type:'response.output_item.done',item:{type:'reasoning',id:'rs',content:[{type:'reasoning_text',text:'private-thought'}],summary:[],encrypted_content:'stream-opaque'}},{type:'response.completed',response:{id:'r',output:[{type:'reasoning',id:'rs',content:[],summary:[],encrypted_content:'terminal-opaque'}]}}])m.push(Buffer.from('data: '+JSON.stringify(e)+'\n\n'));
 const response=m.finish(),next=analyzeModelRequest(Buffer.from(JSON.stringify({input:[{type:'reasoning',summary:[],encrypted_content:'stream-opaque'}]})));
 assert.equal(response.reasoning_fingerprint_version,'encrypted_content_v1');assert.equal(next.reasoning_fingerprint_version,'encrypted_content_v1');
 assert.ok(response.reasoning_fingerprints?.includes(next.reasoning_fingerprints![0]));assert.equal(response.reasoning_fingerprints?.length,2);
 const empty=analyzeModelRequest(Buffer.from(JSON.stringify({input:[{type:'reasoning',id:'r',summary:[]}]})));assert.deepEqual(empty.reasoning_fingerprints,[]);
 assert.doesNotMatch(JSON.stringify({response,next}),/private-thought|stream-opaque|terminal-opaque/);
});
