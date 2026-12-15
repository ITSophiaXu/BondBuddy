import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import {Pool} from 'pg';
import {BlobServiceClient} from '@azure/storage-blob';
import {createServer} from '@bondbuddy/api';
import {azureBlobs,digest} from '@bondbuddy/api/data';
import {uploadSyntheticAudit,uploadSyntheticReference} from '@bondbuddy/api/test-authoring-source';
import {recordWorkerHeartbeat} from '@bondbuddy/api/trial-guard';
import {emptyUpdateDetails,reportingWindow,type SourceProspectus} from '@bondbuddy/contracts';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import {fileAuthoringStage,fileAuthoringDeliveryStage,validFileResult} from './file-authoring-stage.js';
import {chapterAcceptanceStages} from './file-authoring-chapters.js';
import {inputLockStage,materialsReadyStage,runPipelineOnce} from './run-pipeline.js';
import {isolatedTestDatabase} from './test-database.js';

const connection=process.env.BB_TEST_AZURITE_CONNECTION_STRING;
const enabled=process.platform==='linux'&&!!connection&&!!process.env.BONDBUDDY_TEST_CODEX_SANDBOX&&!!process.env.BB_TEST_DATABASE_URL;

function syntheticChapterDocument(kind:'audit'|'reference'|'conflict'){
  return execFileSync(process.env.BONDBUDDY_TEST_PYTHON??'python3',['-c',`
from docx import Document
import sys
d=Document()
audit=sys.argv[1]=='audit'
if audit:
    d.add_paragraph('合成目标发行人')
else:
    d.add_paragraph('第一节 风险提示')
    amount='51.00' if sys.argv[1]=='conflict' else '50.00'
    d.add_paragraph('截至2024年末，发行人合并资产总计为'+amount+'万元。')
    d.add_paragraph('第二节 财务信息')
d.add_paragraph('发行人合并资产负债表 单位：万元')
t=d.add_table(rows=2,cols=2)
t.cell(0,0).text='项目'
t.cell(0,1).text='2025年末' if audit else '2024年末'
t.cell(1,0).text='资产总计'
t.cell(1,1).text='100.00' if audit else '50.00'
d.save(sys.stdout.buffer)
`,kind]);
}

for(const scenario of ['direct','chapter','conflict'])test(scenario==='conflict'
  ?'synthetic chapter conflict: wrong prose against the same table fact cannot be delivered'
  :`synthetic ${scenario} update: API → leased task → measured fake CLI → host-rendered revision → authorized download`,
  {skip:!enabled,timeout:180000},async t=>{
    const chapters=scenario!=='direct';
    const pool=new Pool({connectionString:await isolatedTestDatabase(undefined,`task-runtime-${scenario}`)});
    const container=`bb-task-${randomUUID()}`,blobs=azureBlobs(connection!,container);
    const origin='http://bondbuddy.test',owner=randomUUID(),issuer='合成目标发行人';
    let active=owner;
    const app=createServer({pool,blobs,allowedOrigin:origin,principal:async()=>({userId:active,csrfVerified:true}),
      enableSyntheticQueue:true,enableSubscriptionBilling:false,enablePaidAuthoring:false,enablePaidReview:false,enableOutcomePricing:false});
    const group=process.env.BB_DIRECT_DOCX_WORKER_GROUP;
    process.env.BB_DIRECT_DOCX_WORKER_GROUP='synthetic-runtime';
    t.after(async()=>{
      if(group===undefined)delete process.env.BB_DIRECT_DOCX_WORKER_GROUP;else process.env.BB_DIRECT_DOCX_WORKER_GROUP=group;
      await app.close();await pool.end();
      await BlobServiceClient.fromConnectionString(connection!).getContainerClient(container).deleteIfExists();
    });
    const post=(url:string,payload:Record<string,unknown>)=>app.inject({method:'POST',url,headers:{origin},payload});
    const get=(url:string)=>app.inject({method:'GET',url,headers:{origin}});
    await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'runtime_'+owner.slice(0,8)]);
    const project=await post('/api/v1/projects',{name:'Synthetic task runtime',kind:'update',issuer_name:issuer,market:'sse',offering:'private',
      update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1',target_reporting_periods:reportingWindow('sse','private','2025-12-31')}});
    assert.equal(project.statusCode,201,project.body);
    const id=project.json().project_id,path=`/api/v1/projects/${id}`;
    const audit=await uploadSyntheticAudit(app,id,chapters?syntheticChapterDocument('audit'):undefined);
    const reference=await uploadSyntheticReference(app,id,chapters?syntheticChapterDocument(scenario==='conflict'?'conflict':'reference'):undefined);
    const current=(await get(path)).json();
    const aligned=await app.inject({method:'PATCH',url:path,headers:{origin,'if-match':String(current.draft_revision)},
      payload:{update_details:{...current.update_details,source_prospectuses:current.update_details.source_prospectuses.map((source:SourceProspectus)=>({
        ...source,issuer_name:issuer,relation:'same_issuer',reporting_periods:reportingWindow('sse','private','2024-12-31'),
        update_confirmation:{same_offering:true,target_issuer_name:issuer,target_market:'sse',target_offering:'private'}}))}}});
    assert.equal(aligned.statusCode,200,aligned.body);
    const message=await post(path+'/messages',{message_id:randomUUID(),submission_request_id:randomUUID(),expected_message_version:null,
      body:'合成测试：更新至 2025 年末。',material_versions:[]});
    assert.equal(message.statusCode,201,message.body);
    const messages=(await get(path+'/messages')).json().project_message_set_ref;
    await recordWorkerHeartbeat(pool,{workerId:'synthetic-runtime_worker',startedAt:new Date(),kinds:['run'],runKinds:['update_direct'],concurrency:1});
    const locked=await post(path+'/input-revisions',{...reference,draft_revision:(await get(path)).json().draft_revision,
      material_versions:[...reference.material_versions,audit],project_message_set_ref:messages,requirement_message_ids:messages.message_ids});
    assert.equal(locked.statusCode,201,locked.body);
    const {input_hash,input_revision}=locked.json();
    const started=await post('/api/v1/runs/execute',{execution_request_id:randomUUID(),project_id:id,input_revision,input_hash,
      task_kind:'update',input_manifest_ref:'synthetic',storage_origin:'cloud',workspace_id:'synthetic'});
    assert.equal(started.statusCode,202,started.body);
    const runId=started.json().run_id;
    const config={...loadCodexAdapterConfig({}),command:[process.execPath,fileURLToPath(new URL('../test-fixtures/codex/fake-file-authoring.mjs',import.meta.url))]};
    const [generation,delivery]=chapters?chapterAcceptanceStages({config,runId}):
      [fileAuthoringStage({config}),fileAuthoringDeliveryStage({model:()=>assert.fail('Unexpected repair in synthetic single-call update')})];
    let replays=0;
    const status=await runPipelineOnce({pool,blobs,runKinds:['update_direct'],stages:[inputLockStage,materialsReadyStage,generation,
      {...delivery,run:async ctx=>{
        const saved=ctx.values.get('model_generation');
        assert.ok(validFileResult(saved,ctx));
        assert.equal(saved.summary.format_execution,'direct-docx-v1');
        assert.ok(saved.files['financial-plan.json']);
        assert.equal(saved.files['clean.docx'],undefined);
        if(chapters){
          const report=JSON.parse((await blobs.get(saved.files['chapter-report.json'].key)).toString());
          assert.deepEqual(report.chapters.map((c:{id:string})=>c.id),['ch0001','ch0003']);
          assert.deepEqual(report.edited,['p00002','t00005/r0/c1/p0','t00005/r1/c1/p0']);
          assert.equal(report.financial.coverage.correct,2);
        }
        const replay=await generation.run(ctx);
        assert.equal(replay.kind,'done');
        assert.deepEqual(replay.value,saved);
        if(chapters){
          const checkpoint={...ctx.checkpoint};
          delete checkpoint.model_generation;
          const journalReplay=await generation.run({...ctx,checkpoint});
          assert.equal(journalReplay.kind,'done');
          assert.ok(validFileResult(journalReplay.value,ctx));
          assert.deepEqual(journalReplay.value.files['chapter-report.json'],saved.files['chapter-report.json']);
        }
        replays++;
        const result=await delivery.run(ctx);
        assert.equal(result.kind,'deliver');
        assert.equal(result.deliveryPolicy,'generated_revision_v1');
        assert.equal(result.cleanBytes,undefined);
        assert.notEqual(digest(result.bytes),saved.files['baseline.docx'].sha256);
        return result;
      }}],onUnexpectedError:error=>assert.fail(JSON.stringify(error))});
    assert.equal(status,scenario==='conflict'?'failed':'succeeded');
    assert.equal(replays,scenario==='conflict'?0:1);
    const calls=await pool.query('SELECT logical_call_id,outcome,usage_status,total_tokens FROM bb_provider_call_observations WHERE run_id=$1',[runId]);
    assert.deepEqual(calls.rows.map(row=>row.logical_call_id).sort(),
      chapters?['chapter-ch0001-v1','chapter-ch0003-v1']:['file-authoring-v1']);
    for(const call of calls.rows){
      assert.equal(call.outcome,'completed');
      assert.equal(call.usage_status,'measured');
      assert.equal(Number(call.total_tokens),150);
    }
    const run=(await get(`/api/v1/runs/${runId}`)).json();
    if(scenario==='conflict'){
      assert.equal(run.state,'failed');
      assert.ok(!run.artifact_id);
      const job=await pool.query('SELECT checkpoint FROM bb_jobs WHERE run_id=$1',[runId]);
      assert.equal(job.rows[0].checkpoint.stages.model_generation.chapter_error,'CHAPTER_FINANCIAL_MISMATCH');
      return;
    }
    assert.equal(run.state,'succeeded');
    const artifactPath=`/api/v1/artifacts/${run.artifact_id}`;
    const artifact=(await get(artifactPath)).json();
    assert.equal(artifact.word_delivery.delivery_policy,'generated_revision_v1');
    assert.equal(artifact.word_delivery.clean_artifact_id,undefined);
    const download=await get(artifact.download_url);
    assert.equal(download.statusCode,200);
    assert.equal(digest(download.rawPayload),artifact.sha256);
    active=randomUUID();
    assert.equal((await get(artifactPath)).statusCode,404);
  });
