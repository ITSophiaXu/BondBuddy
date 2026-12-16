import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import type {AddressInfo} from 'node:net';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {UsageAdmissionFailure,usageAdmissionCode} from '@bondbuddy/contracts';
import {runCodexProcess,DEFAULT_DISABLED_FEATURES,classifyCodexResult,type CodexAdapterConfig} from './codex-adapter.js';
for(const reason of ['credits','platform_budget','task_budget','pricing_unavailable','recording_unavailable','request_unverifiable'] as const)test(`synthetic CLI ${reason} stops promptly and preserves one completed request`,async()=>{
 let calls=0,limit=0;const upstream=createServer(async(req,res)=>{calls++;let body='';for await(const chunk of req)body+=chunk;limit=JSON.parse(body).max_output_tokens;res.setHeader('content-type','application/json');res.end(JSON.stringify({usage:{input_tokens:100,input_tokens_details:{cached_tokens:80},output_tokens:10}}));});
 await new Promise<void>(resolve=>upstream.listen(0,'127.0.0.1',resolve));
 const root=await mkdtemp(join(tmpdir(),'bb-usage-cli-'));
 const config:CodexAdapterConfig={command:[process.execPath,fileURLToPath(new URL('../test-fixtures/codex/usage-codex.mjs',import.meta.url))],model_id:'synthetic',model_provider:'synthetic',base_url:'http://127.0.0.1:'+(upstream.address() as AddressInfo).port,wire_api:'responses',model_config_version:'synthetic',reasoning_effort:null,credential:{kind:'env',name:'BB_SYNTHETIC_UNUSED'},work_root:root,timeout_ms:15000,kill_grace_ms:100,max_output_bytes:100000,max_schema_reasks:0,disabled_features:DEFAULT_DISABLED_FEATURES,path_env:process.env.PATH??''};
 try{
  let requests=0;const start=Date.now();
  const result=await runCodexProcess(config,{prompt:'REQUESTS:2',cwd:root,home:root,codexHome:root,schemaFile:null,ephemeral:true,resumeThreadId:null,usageBilling:{maxOutputTokens:32,beforeDispatch:async()=>{if(++requests>1)throw new UsageAdmissionFailure(reason);}},onGatewayRecord:async()=>{}});
  assert.equal(result.stop,'usage_blocked');assert.equal(calls,1);assert.equal(limit,32);assert.ok(Date.now()-start<10000);
  const classified=classifyCodexResult(result,()=>({ok:false}));assert.equal(classified.error_code,usageAdmissionCode(reason));assert.equal(classified.outcome,reason==='credits'?'pending_reconcile':'failed');
 }finally{await new Promise<void>(resolve=>upstream.close(()=>resolve()));await rm(root,{recursive:true,force:true});}
});
