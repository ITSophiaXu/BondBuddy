// Real release-pinned CLI, synthetic loopback Responses API; never calls a supplier.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createServer} from 'node:http';
import {mkdtemp,mkdir,writeFile,readFile,chmod,rm} from 'node:fs/promises';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {crc32,deflateSync} from 'node:zlib';
import {existsSync} from 'node:fs';
import {CODEX_TASK_PROFILES} from '../../../apps/worker/dist/codex-task-profiles.js';
import {loadCodexAdapterConfig,runCodexProcess} from '../../../apps/worker/dist/codex-adapter.js';
import {reviewFixture} from '../../../packages/domain/dist/review-test-fixtures.js';
import {reviewPromptRecordId} from '../../../apps/worker/dist/review-record-context.js';
import {createReviewToolTrace} from '../../../apps/worker/dist/review-tools.js';
import {loadReviewAuditKnowledge} from '../../../apps/worker/dist/review-knowledge.js';

const binary=process.env.BB_TEST_CODEX_BIN;
const flatten=value=>typeof value==='string'?value:Array.isArray(value)?value.map(flatten).join('\n'):value&&typeof value==='object'?Object.values(value).map(flatten).join('\n'):'';
const tools=(value,namespace)=>Array.isArray(value)?value.flatMap(x=>x.type==='namespace'?tools(x.tools,x.name):[{...x,namespace}]):[];
function png(){const chunk=(name,data)=>{const h=Buffer.alloc(8);h.writeUInt32BE(data.length);h.write(name,4);const c=Buffer.alloc(4);c.writeUInt32BE(crc32(Buffer.concat([h.subarray(4),data])));return Buffer.concat([h,data,c]);};const h=Buffer.alloc(13);h.writeUInt32BE(16);h.writeUInt32BE(16,4);h[8]=8;const pixels=Buffer.alloc(17*16,255);for(let i=0;i<16;i++)pixels[i*17]=0;return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',h),chunk('IDAT',deflateSync(pixels)),chunk('IEND',Buffer.alloc(0))]);}
for(const provider of ['deepseek','copilot_enterprise'])for(const role of Object.keys(CODEX_TASK_PROFILES))
test(`native task profile: ${provider}/${role}`,{skip:!binary?'set BB_TEST_CODEX_BIN':process.platform!=='linux'?'Linux sandbox required':false,timeout:60000},async t=>{
  const cache=join(homedir(),'.cache');await mkdir(cache,{recursive:true});
  const root=await mkdtemp(join(cache,'bb1971-')),cwd=join(root,'cwd'),home=join(root,'home'),ch=join(root,'codex-home');
  for(const p of [cwd,home,ch,join(cwd,'scratch'),join(cwd,'output')])await mkdir(p,{recursive:true});
  t.after(()=>rm(root,{recursive:true,force:true}));
  const version=await promisify(execFile)(binary,['--version']);assert.equal(version.stdout.trim(),'codex-cli 0.167.0');
  await writeFile(join(cwd,'task.md'),'SYNTHETIC TASK: return the requested synthetic result.');
  await writeFile(join(cwd,'input.json'),JSON.stringify({version:'codex-file-input-v1',input_hash:'a'.repeat(64),materials:[],knowledge:[],delivery_policy:'generated_revision_v1',format_policy:{version:'direct-docx-v1'}}));
  const tokenName='BB1971_SYNTHETIC_TOKEN',prior=process.env[tokenName];process.env[tokenName]='synthetic-profile-only';
  t.after(()=>{if(prior===undefined)delete process.env[tokenName];else process.env[tokenName]=prior;});
  const helper=join(root,'auth-helper'),wrapper=join(root,'wrapper.mjs');
  await writeFile(helper,`#!${process.execPath}\nprocess.stdout.write('synthetic-profile-only\\n');\n`);await chmod(helper,0o700);
  await writeFile(wrapper,`import {spawn} from 'node:child_process';const args=process.argv.slice(2).map(x=>x.startsWith('model_providers.copilot_enterprise.auth.command=')?'model_providers.copilot_enterprise.auth.command='+JSON.stringify(${JSON.stringify(helper)}):x);const p=spawn(${JSON.stringify(binary)},args,{stdio:'inherit'});p.on('close',c=>process.exit(c??99));`);
  const opts={};
  if(role==='file'){
    opts.fileAuthoring=true;opts.directDocx=true;opts.fileCompletion=true;
    // The real Stop hook checks availability. Synthetic fixtures carry no delivery claim.
    await writeFile(join(cwd,'output/tracked.docx'),'SYNTHETIC_PROTOCOL_FIXTURE');
    await writeFile(join(cwd,'output/delivery.md'),'Synthetic protocol fixture.');
  }
  if(role==='materials'){opts.materialDataFile=join(cwd,'materials.json');await writeFile(opts.materialDataFile,JSON.stringify({materials:[]}));}
  if(role==='review'){
    const f=reviewFixture();f.addRecord('disclosed','合成甲公司 营业收入100.00');
    const records=f.records.map(r=>({...r,source_kind:'disclosure'}));
    const data={input:{input_hash:'f'.repeat(64),evidence:{...f.ctx,records},rule_context:null,rule_packs:[],formatting_requirements:[],requirements:[],scope:{mode:'full_review',finding_ids:[]},report_version:1,created_at:'2026-10-02T08:00:00Z',limitations:[]},knowledge:await loadReviewAuditKnowledge(),allowed_target_ids:[reviewPromptRecordId(records[0])]};
    opts.reviewDataFile=join(cwd,'review.json');opts.reviewTraceFile=join(root,'review-trace.json');
    await writeFile(opts.reviewDataFile,JSON.stringify(data));await writeFile(opts.reviewTraceFile,JSON.stringify(createReviewToolTrace(data)));
  }
  if(role==='image'){opts.imageFile=join(root,'input.png');await writeFile(opts.imageFile,png());}
  const seen=[];let normal=0;
  const server=createServer(async(req,res)=>{
    const chunks=[];for await(const c of req)chunks.push(c);const body=JSON.parse(Buffer.concat(chunks).toString());
    const declared=tools(body.tools),compact=role==='file'&&declared.length===0,text=flatten([body.instructions,body.input]);
    seen.push({compact,shared:text.includes(CODEX_TASK_PROFILES[role].instructions),generic:text.includes('You are a coding agent running in the Codex CLI'),tools:declared.map(x=>x.name),image:text.includes('data:image/')});
    let item;if(compact)item={type:'message',id:'summary',role:'assistant',status:'completed',content:[{type:'output_text',text:'SYNTHETIC_HANDOFF: continue the same task from scratch/progress.txt.',annotations:[]}]};
    else if(role==='file'&&++normal<=2){const tool=declared.find(x=>x.name==='exec_command');assert.ok(tool);item={type:'function_call',id:'fc_write_'+normal,call_id:'call_write_'+normal,name:tool.name,...(tool.namespace?{namespace:tool.namespace}:{}),arguments:JSON.stringify({cmd:normal===1?"printf 'SYNTHETIC_SAVED_PROGRESS' > scratch/progress.txt":"cat scratch/progress.txt",max_output_tokens:1000})};}
    else item={type:'message',id:'done',role:'assistant',status:'completed',content:[{type:'output_text',text:'{"ok":true}',annotations:[]}]};
    const overFileLimit = provider === 'deepseek' ? 257000 : 129000;
    let tokens=100;
    if(role==='file'&&!compact){
      if(normal===1&&provider==='deepseek')tokens=129000;
      if(normal===2)tokens=overFileLimit;
    }
    const response={id:'resp_'+seen.length,object:'response',status:'completed',model:provider==='deepseek'?'deepseek-flash':'gpt-6-sol',output:[item],usage:{input_tokens:tokens,output_tokens:5,total_tokens:tokens+5,input_tokens_details:{cached_tokens:0},output_tokens_details:{reasoning_tokens:0}}};
    res.writeHead(200,{'content-type':'text/event-stream'});
    for(const e of [{type:'response.created',response:{...response,status:'in_progress',output:[]}},{type:'response.output_item.added',output_index:0,item},{type:'response.output_item.done',output_index:0,item},{type:'response.completed',response}])res.write('event: '+e.type+'\ndata: '+JSON.stringify(e)+'\n\n');res.end();
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));t.after(()=>new Promise(resolve=>{server.closeAllConnections();server.close(resolve);}));
  const env=provider==='deepseek'?{BB_CODEX_PROVIDER:'deepseek',BB_CODEX_MODEL:'deepseek-flash',BB_CODEX_CREDENTIAL_ENV:tokenName,BB_MODEL_GATEWAY_MODE:'off'}:{BB_CODEX_AUTH_MODE:'copilot_enterprise',BB_CODEX_PROVIDER:'copilot_enterprise',BB_CODEX_MODEL:'gpt-6-sol',BB_CODEX_BASE_URL:'https://api.enterprise.githubcopilot.com',BB_CODEX_REASONING_EFFORT:'max',BB_CODEX_CONFIG_VERSION:'synthetic-profiles',BB_COPILOT_OAUTH_FILE:'/run/secrets/bb-copilot-oauth',BB_MODEL_GATEWAY_MODE:'off'};
  const c={...loadCodexAdapterConfig(env),base_url:'http://127.0.0.1:'+server.address().port,command:[process.execPath,wrapper],timeout_ms:45000,work_root:root};
  const result=await runCodexProcess(c,{prompt:'SYNTHETIC task-profile protocol; return the synthetic result.',cwd,home,codexHome:ch,schemaFile:null,ephemeral:true,resumeThreadId:null,...opts,captureExecLog:true,gatewayLog:()=>{}});
  assert.equal(result.turn_completed,true,result.exec_log?.bytes.toString().slice(-3500));assert.equal(result.stop,null);
  assert.ok(seen.length>0);assert.ok(seen.every(x=>x.shared&&!x.generic),JSON.stringify(seen));
  const first=seen.find(x=>!x.compact);
  t.diagnostic(JSON.stringify({provider,role,requests:seen.length,compactions:seen.filter(x=>x.compact).length,tools:first.tools}));
  if(role==='file'){assert.equal(seen.filter(x=>x.compact).length,1);assert.equal(seen.findIndex(x=>x.compact),2,'compaction must follow the second normal response');assert.ok(existsSync(join(cwd,'scratch/progress.txt')),result.exec_log?.bytes.toString().slice(-4500));assert.equal(await readFile(join(cwd,'scratch/progress.txt'),'utf8'),'SYNTHETIC_SAVED_PROGRESS');}
  else {assert.ok(!first.tools.includes('exec_command'));assert.ok(!first.tools.includes('apply_patch'));assert.ok(!first.tools.includes('exec'));}
  if(role==='materials')assert.ok(first.tools.some(x=>x.includes('list_materials')),result.exec_log?.bytes.toString().slice(-3500));
  if(role==='review')assert.ok(first.tools.some(x=>x.includes('check_financial')),result.exec_log?.bytes.toString().slice(-3500));
  if(role==='image')assert.equal(first.image,true);
});
