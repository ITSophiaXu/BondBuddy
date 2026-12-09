// Runtime reproduction against unmodified b46648c6 production sources.
// Synthetic DOCX and in-memory storage/SQL seams; no database or model connection.
// Windows cannot run the Linux Codex sandbox: its preflight is mocked;
// storage/SQL reads and the prior-attempt lookup also use explicit test seams.
import assert from 'node:assert/strict';
import {after, mock, test} from 'node:test';
import {mkdtemp, mkdir, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {syncBuiltinESMExports} from 'node:module';
import childProcess from 'node:child_process';
import yazl from 'yazl';

const root=resolve(import.meta.dirname,'..');
const evidence=join(root,'work/deadline-repro');
await mkdir(evidence,{recursive:true});
const observations=[];
const observe=(name,value)=>{observations.push({name,...value});console.log(JSON.stringify({name,...value}));};
const workRoot=await mkdtemp(join(tmpdir(),'bb-deadline-repro-'));
const originalEnv={...process.env};
Object.assign(process.env,{
  BB_CODEX_BIN:process.execPath,BB_CODEX_WORK_ROOT:workRoot,BB_MODEL_GATEWAY_MODE:'off',
  BB_CODEX_CREDENTIAL_ENV:'SYNTHETIC_UNUSED_MODEL_KEY',SYNTHETIC_UNUSED_MODEL_KEY:'synthetic-unused',
});
delete process.env.BB_CODEX_AUTH_FILE;
delete process.env.BB_CODEX_AUTH_MODE;
let modelSpawns=0,permissionPreflights=0;
mock.method(childProcess,'spawn',()=>{modelSpawns++;throw Error('UNEXPECTED_MODEL_SPAWN');});
syncBuiltinESMExports();
mock.module('../apps/worker/dist/codex-file-permissions.js',{
  namedExports:{filePermissionArgs:()=>[],verifyFilePermissions:async()=>{permissionPreflights++;}},
});

const {recordPotentialCall}=await import('../apps/api/dist/queue.js');
const {digest,Problem}=await import('../apps/api/dist/data.js');
const {resetProcessGateForTests}=await import('../apps/api/dist/evidence-gate.js');
const {emptyUpdateDetails}=await import('../packages/contracts/dist/index.js');
const {fileAuthoringStage,fileAuthoringDeliveryStage}=await import('../apps/worker/dist/file-authoring-stage.js');
const {codexModelStage}=await import('../apps/worker/dist/run-pipeline.js');
const {CodexDurableJournal}=await import('../apps/worker/dist/durable-probe-journal.js');
const {auditDirectTables}=await import('../apps/worker/dist/direct-table-coverage.js');
const {DIRECT_DOCX_RULE_LIST_VERSION}=await import('../apps/worker/dist/direct-docx-rules.js');
mock.method(CodexDurableJournal.prototype,'latestAttempt',async()=>null);

const lease={jobId:'synthetic-job',runId:'synthetic-run',owner:'synthetic-owner',token:'synthetic-token',checkpoint:{},attempts:1};
const deadline=new Date(Date.now()+60_000).toISOString();
const errorInfo=e=>({status:e.status,code:e.code,message:e.message,stack:e.stack});

test('real queue rejects table-repair deadline before any SQL, while supported calls reach SQL',async()=>{
  for(const [logical,capture,hasDeadline,expected] of [
    ['file-authoring-v1',true,true,'sql_reached'],
    ['file-authoring-size-repair-1',true,true,'sql_reached'],
    ['file-authoring-direct-financial-repair-v1',true,true,'sql_reached'],
    ['file-authoring-direct-table-repair-v1',false,true,'Invalid file authoring deadline'],
    ['file-authoring-direct-table-repair-v1',false,false,'sql_reached'],
    ['file-authoring-direct-table-repair-v1',true,true,'Invalid file recovery capture identity'],
  ]){
    let queries=0;
    resetProcessGateForTests();
    const sentinel=async()=>{queries++;throw new Problem(409,'CAPABILITY_NOT_READY','SYNTHETIC_SQL_BOUNDARY');};
    const pool={connect:sentinel,query:sentinel};
    let thrown;
    try {await recordPotentialCall(pool,lease,logical,1,{fileAuthoringRecoveryCapture:capture,
      ...(hasDeadline?{fileAuthoringDeadlineAt:deadline}:{})});}catch(e){thrown=e;}
    assert.ok(thrown,'the sentinel or real validation must reject');
    if(expected==='sql_reached')assert.ok(queries>0,`${logical} must pass metadata validation`);
    else {assert.equal(queries,0);assert.equal(thrown.status,422);assert.equal(thrown.code,'VALIDATION_FAILED');assert.equal(thrown.message,expected);}
    observe('queue_matrix',{logical,capture,hasDeadline,queries,outcome:queries?'passed_metadata_validation':thrown.message,error:errorInfo(thrown)});
  }
});

async function docx(xml){
  const zip=new yazl.ZipFile();
  const entries={
    '[Content_Types].xml':'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
    '_rels/.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    'word/document.xml':xml,
  };
  for(const [name,text] of Object.entries(entries))zip.addBuffer(Buffer.from(text),name);
  const chunks=[];
  const done=new Promise((res,rej)=>{zip.outputStream.on('data',c=>chunks.push(c));zip.outputStream.once('end',()=>res(Buffer.concat(chunks)));zip.outputStream.once('error',rej);});
  zip.end();return done;
}
async function fixture(){
  const author='BondBuddy-synthetic',hash='a'.repeat(64);
  const xml=deleted=>`<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Synthetic table deletion reproduction</w:t></w:r></w:p><w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="4000"/></w:tblGrid><w:tr>${deleted?`<w:trPr><w:del w:id="1" w:author="${author}" w:date="2026-12-10T00:00:00Z"/></w:trPr>`:''}<w:tc><w:p><w:r><w:t>Synthetic amount 100</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:sectPr/></w:body></w:document>`;
  const baseline=await docx(xml(false)),tracked=await docx(xml(true));
  const pin={material_id:'synthetic-source',material_version:1,sha256:digest(baseline),role:'historical'};
  const input={requirements:[],materials:[{pin,filename:'synthetic-source.docx',mediaType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',objectKey:'synthetic-source',records:[],pending:[]}],
    manifest:{issuer_name:'Synthetic issuer',market:'sse',offering:'private',update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1'},materials:[pin],
      authoring:{version:'unified_v1',requirements:[],source_prospectuses:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval',
        direct_rule_list_version:DIRECT_DOCX_RULE_LIST_VERSION,format_policy:{version:'direct-docx-v1',mode:'preserve_docx',selection:'automatic',
          template:{kind:'material',material_id:pin.material_id,material_version:1,sha256:pin.sha256}}}}};
  const objects=new Map([['synthetic-source',baseline]]);
  const base='owners/synthetic-owner/projects/synthetic-project/runs/synthetic-run/file-authoring/first/';
  const file=(name,bytes)=>{const key=base+name;objects.set(key,bytes);return{key,sha256:digest(bytes),byte_size:bytes.length};};
  const locked=Buffer.from(JSON.stringify({input_hash:hash,baseline_sha256:digest(baseline),revision_author:author}));
  const result={version:'codex-file-word-v1',input_hash:hash,files:{'tracked.docx':file('tracked.docx',tracked),'baseline.docx':file('baseline.docx',baseline),'input.json':file('input.json',locked)},
    summary:{format_execution:'direct-docx-v1',rule_list_version:DIRECT_DOCX_RULE_LIST_VERSION}};
  const prompt=Buffer.from('Synthetic saved prompt: reproduce metadata validation before provider spawn.');
  objects.set('synthetic-prompt-object',prompt);
  const sql=[];
  const pool={query:async(q)=>{
    const text=typeof q==='string'?q:q.text;sql.push(text);
    if(text.startsWith('SELECT object_key,content_sha256 FROM bb_snapshot_refs'))return{rows:[{object_key:'synthetic-prompt-object',content_sha256:digest(prompt)}],rowCount:1};
    if(text.includes('active_execution_ms + CASE'))return{rows:[{job_type:'update_direct',used_ms:0}],rowCount:1};
    throw Error('UNEXPECTED_SQL: '+text.slice(0,100));
  }};
  const ctx={run:{id:lease.runId,owner_user_id:lease.owner,project_id:'synthetic-project',input_hash:hash,task_kind:'update',input_revision:1},
    lease:{...lease,checkpoint:{}},checkpoint:{file_authoring_direct_table_repair_prompt:{snapshot_id:'synthetic-prompt'}},pool,
    values:new Map([['model_generation',result]]),signal:new AbortController().signal,
    blobs:{getIfExists:async key=>objects.get(key)??null,getIfExistsBounded:async key=>objects.get(key)??null,put:async(key,bytes)=>{objects.set(key,bytes);}}};
  return{ctx,input,result,baseline,tracked,author,objects,sql};
}

test('real Python table audit identifies one deleted table without a decision',async()=>{
  const f=await fixture();
  const audit=await auditDirectTables(f);
  assert.equal(audit.source_tables,1);assert.equal(audit.deleted_source_tables.length,1);
  assert.deepEqual(audit.issues,[{source_table_id:'docx/t/0',reason:'missing_or_duplicate_decision'}]);
  await writeFile(join(evidence,'synthetic-baseline.docx'),f.baseline);
  await writeFile(join(evidence,'synthetic-tracked.docx'),f.tracked);
  observe('actual_python_audit',{audit});
});

test('real fileAuthoringStage -> codexModelStage -> durable journal -> queue rejects the table repair',async()=>{
  const f=await fixture();
  const feedback=Buffer.from(JSON.stringify(await auditDirectTables(f)));
  const key='owners/synthetic-owner/projects/synthetic-project/runs/synthetic-run/file-authoring/quality/synthetic-feedback.json';f.objects.set(key,feedback);
  let prepared=false,deadlineAt;
  const stage=fileAuthoringStage({load:async()=>f.input,directRepair:{kind:'table',previous:f.result,feedback:{key,sha256:digest(feedback),byte_size:feedback.length}},
    model:options=>{
      const original=options.fileWorkspace.prepare;
      options.fileWorkspace.prepare=async cwd=>{await original(cwd);prepared=true;deadlineAt=options.fileWorkspace.deadlineAt;};
      return codexModelStage(options);
    }});
  let thrown;try{await stage.run(f.ctx);}catch(e){thrown=e;}
  observe('repair_call_chain_before_assertions',{prepared,deadlineAt,modelSpawns,sql:f.sql,error:thrown?errorInfo(thrown):null});
  assert.equal(prepared,true);assert.ok(Date.parse(deadlineAt)>Date.now());
  assert.equal(thrown?.message,'Invalid file authoring deadline');assert.equal(thrown?.code,'VALIDATION_FAILED');
  assert.equal(modelSpawns,0);assert.equal(f.sql.length,2);
  observe('actual_repair_call_chain',{prepared,deadlineAt,modelSpawns,sql:f.sql,error:errorInfo(thrown)});
});

test('delivery stage automatically triggers this repair and propagates the exception instead of delivering',async()=>{
  const f=await fixture();
  let financeCalls=0;
  const stage=fileAuthoringDeliveryStage({load:async()=>f.input,
    renderDirect:async()=>({clean:f.baseline,pages:{version:'direct-docx-page-v1',status:'passed',baseline_pages:1,result_pages:1,ratio:1,minimum_ratio:.7,libreoffice_version:'synthetic-not-rendered'}}),
    financialCheck:async()=>{financeCalls++;return{version:'direct-financial-v1',status:'passed',compared:1,issues:[],unchecked:[]};}});
  let thrown;try{await stage.run(f.ctx);}catch(e){thrown=e;}
  assert.equal(financeCalls,1);assert.equal(thrown?.message,'Invalid file authoring deadline');
  assert.equal(thrown?.status,422);assert.equal(modelSpawns,0);
  assert.ok([...f.objects.keys()].some(k=>k.endsWith('/table-feedback.json')));
  observe('actual_delivery_auto_repair',{financeCalls,tableFeedbackSaved:true,deliveryOutcome:'threw_exception',modelSpawns,error:errorInfo(thrown)});
});

after(async()=>{
  observe('test_boundaries',{modelSpawns,permissionPreflights,database:'synthetic query seam, no connection',
    actual:'table audit, repair preparation, deadline creation, stage orchestration, durable journal metadata, queue validation',
    simulated:'model sandbox preflight, prior-attempt lookup, snapshot/database reads, object store, page rendering, financial result'});
  await writeFile(join(evidence,'observations.json'),JSON.stringify({commit:'b46648c6972c2750fcccd56afe9df1de6d8a8147',node:process.version,platform:process.platform,observations},null,2)+'\n');
  // Keep the synthetic attempt directories and evidence for inspection.
  for(const name of Object.keys(process.env))if(!(name in originalEnv))delete process.env[name];
  Object.assign(process.env,originalEnv);mock.restoreAll();syncBuiltinESMExports();
});
