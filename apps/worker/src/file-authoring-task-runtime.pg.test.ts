import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import test from 'node:test';
import {Pool} from 'pg';
import {BlobServiceClient} from '@azure/storage-blob';
import {createServer} from '@bondbuddy/api';
import {azureBlobs,digest} from '@bondbuddy/api/data';
import {uploadSyntheticAudit,uploadSyntheticReference} from '@bondbuddy/api/test-authoring-source';
import {recordWorkerHeartbeat} from '@bondbuddy/api/trial-guard';
import {emptyUpdateDetails,reportingWindow,type SourceProspectus} from '@bondbuddy/contracts';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import {validFileResult} from './file-authoring-stage.js';
import {modelGenerationRouter} from './model-generation-router.js';
import {historicalWordDeliveryStage} from './historical-word-stage.js';
import {inputLockStage,materialsReadyStage,runPipelineOnce} from './run-pipeline.js';
import {isolatedTestDatabase} from './test-database.js';

const connection=process.env.BB_TEST_AZURITE_CONNECTION_STRING;
const enabled=process.platform==='linux'&&!!connection&&!!process.env.BONDBUDDY_TEST_CODEX_SANDBOX&&!!process.env.BB_TEST_DATABASE_URL;

function syntheticChapterDocument(kind:string){
  return execFileSync(process.env.BONDBUDDY_TEST_PYTHON??'python3',['-c',`
from docx import Document
import sys
d=Document()
audit=sys.argv[1]=='audit'
if audit:
    d.add_paragraph('合成目标发行人')
else:
    d.add_paragraph('第一节 风险提示 '+sys.argv[1])
    amount='51.00' if sys.argv[1]=='conflict' else '50.00'
    d.add_paragraph('截至2024年末，发行人合并资产总计为'+amount+'万元。')
    d.add_paragraph('第二节 财务信息')
d.add_paragraph('发行人合并资产负债表 单位：万元')
t=d.add_table(rows=2,cols=2)
t.cell(0,0).text='项目'
t.cell(0,1).text='2025年末' if audit else '2024年末'
t.cell(1,0).text='资产总计'
t.cell(1,1).text='100.00' if audit else '50.00'
if sys.argv[1] in ('chapter','pending','invalid','resume'):
    for i in range(3,7):
        d.add_paragraph(f'第{i}节 附录')
        d.add_paragraph(f'合成附录{i}待更新')
d.save(sys.stdout.buffer)
`,kind]);
}

for(const scenario of ['direct','chapter','conflict','retry','invalid','pending','timeout','budget','resume'])test(
  `synthetic ${scenario} update: API → pinned router → fake CLI → host delivery or explicit rejection`,
  {skip:!enabled,timeout:180000},async t=>{
    const chapters=scenario!=='direct';
    const six=scenario==='chapter'||scenario==='resume';
    const unresolved=scenario==='pending'||scenario==='timeout';
    const pool=new Pool({connectionString:await isolatedTestDatabase(undefined,`task-runtime-${scenario}`)});
    const container=`bb-task-${randomUUID()}`,blobs=azureBlobs(connection!,container);
    const origin='http://bondbuddy.test',owner=randomUUID(),issuer='合成目标发行人';
    let active=owner;
    const app=createServer({pool,blobs,allowedOrigin:origin,principal:async()=>({userId:active,csrfVerified:true}),
      enableSyntheticQueue:true,enableSubscriptionBilling:false,enablePaidAuthoring:false,enablePaidReview:false,enableOutcomePricing:false});
    const group=process.env.BB_DIRECT_DOCX_WORKER_GROUP;
    const previousEngine=process.env.BB_PROSPECTUS_ENGINE;
    const engine=chapters?'multi-chapter':'whole';
    process.env.BB_PROSPECTUS_ENGINE=engine;
    process.env.BB_DIRECT_DOCX_WORKER_GROUP='synthetic-runtime';
    t.after(async()=>{
      if(group===undefined)delete process.env.BB_DIRECT_DOCX_WORKER_GROUP;else process.env.BB_DIRECT_DOCX_WORKER_GROUP=group;
      if(previousEngine===undefined)delete process.env.BB_PROSPECTUS_ENGINE;else process.env.BB_PROSPECTUS_ENGINE=previousEngine;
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
    const reference=await uploadSyntheticReference(app,id,chapters?syntheticChapterDocument(scenario):undefined);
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
    const config={...loadCodexAdapterConfig({}),...(scenario==='timeout'?{authoring_timeout_ms:6000}:{}),
      command:[process.execPath,fileURLToPath(new URL('../test-fixtures/codex/fake-file-authoring.mjs',import.meta.url))]};
    const generation=modelGenerationRouter({fileRuntime:{config}}),delivery=historicalWordDeliveryStage();
    if(scenario==='budget')await pool.query('UPDATE bb_jobs SET active_execution_ms=$2 WHERE run_id=$1',
      [runId,config.direct_docx_time_limit_ms!-60000]);
    let replays=0;
    const execute=()=>runPipelineOnce({pool,blobs,runKinds:['update_direct'],stages:[inputLockStage,materialsReadyStage,generation,
      {...delivery,run:async ctx=>{
        assert.equal(ctx.checkpoint.input_lock.prospectus_engine,engine);
        process.env.BB_PROSPECTUS_ENGINE=chapters?'whole':'multi-chapter';
        const relocked=await inputLockStage.run(ctx);
        assert.equal(relocked.kind,'done');
        assert.deepEqual(relocked.checkpoint,ctx.checkpoint.input_lock);
        const saved=ctx.values.get('model_generation');
        assert.ok(validFileResult(saved,ctx));
        assert.equal(saved.summary.format_execution,'direct-docx-v1');
        assert.ok(saved.files['financial-plan.json']);
        assert.equal(saved.files['clean.docx'],undefined);
        if(chapters){
          const report=JSON.parse((await blobs.get(saved.files['chapter-report.json'].key)).toString());
          assert.deepEqual(report.chapters.map((c:{id:string})=>c.id),six?
            ['ch0001','ch0003','ch0006','ch0008','ch0010','ch0012']:['ch0001','ch0003']);
          assert.deepEqual(report.edited,['p00002','t00005/r0/c1/p0','t00005/r1/c1/p0',
            ...(six?['p00007','p00009','p00011','p00013']:[])]);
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
    if(scenario==='resume'){
      const first=execute();
      const request=async()=>{
        for(let i=0;i<400;i++){
          const active=await pool.query(`SELECT 1 FROM bb_model_call_attempts a JOIN bb_jobs j ON j.id=a.job_id
            WHERE j.run_id=$1 AND a.status='pending_reconcile'`,[runId]);
          if(active.rowCount)return post(`/api/v1/runs/${runId}/pause`,{reason:'synthetic pause'});
          await delay(50);
        }
        assert.fail('No synthetic attempt started');
      };
      const [paused,response]=await Promise.all([first,request()]);
      assert.equal(response.statusCode,200);
      assert.equal(paused,'paused');
      const partial=await pool.query('SELECT outcome FROM bb_provider_call_observations WHERE run_id=$1',[runId]);
      assert.ok(partial.rows.length>=1&&partial.rows.length<=4);
      assert.ok(partial.rows.every(row=>row.outcome==='completed'));
      assert.equal((await get(`/api/v1/runs/${runId}`)).json().stage,'user_paused');
      process.env.BB_PROSPECTUS_ENGINE='whole';
      const resumed=await post(`/api/v1/runs/${runId}/resume`,{reason:'synthetic resume'});
      assert.equal(resumed.statusCode,200,resumed.body);
    }
    const status=await execute();
    const expected=unresolved?'paused':['conflict','invalid','budget'].includes(scenario)?'failed':'succeeded';
    assert.equal(status,expected);
    assert.equal(replays,expected==='succeeded'?1:0);
    const calls=await pool.query('SELECT logical_call_id,outcome,usage_status,total_tokens,prompt_snapshot_ref,error_code FROM bb_provider_call_observations WHERE run_id=$1',[runId]);
    const run=(await get(`/api/v1/runs/${runId}`)).json();
    assert.equal(run.state,expected);
    if(expected!=='succeeded')assert.ok(!run.artifact_id);
    if(scenario==='budget'){
      assert.equal(calls.rowCount,0);
      return;
    }
    assert.equal(new Set(calls.rows.map(c=>c.prompt_snapshot_ref)).size,calls.rowCount);
    if(unresolved||scenario==='invalid'){
      const first=calls.rows.filter(c=>c.logical_call_id.startsWith('chapter-ch0001-'));
      assert.equal(first.length,unresolved?1:2);
      if(scenario==='timeout')assert.equal(first[0].error_code,'MODEL_TIMEOUT');
      const attempts=await pool.query('SELECT status FROM bb_model_call_attempts WHERE job_id=(SELECT id FROM bb_jobs WHERE run_id=$1)',[runId]);
      assert.equal(attempts.rows.filter(c=>c.status==='pending_reconcile').length,unresolved?1:0);
      assert.ok(calls.rows.some(c=>c.logical_call_id==='chapter-ch0003-v1'&&c.outcome==='completed'&&Number(c.total_tokens)===150));
      if(unresolved){
        assert.equal(run.stage,'provider_reconcile');
        assert.ok(calls.rows.length<=4);
        assert.equal((await post(`/api/v1/runs/${runId}/resume`,{reason:'still unresolved'})).statusCode,409);
        assert.equal(await execute(),'idle');
      }
      return;
    }
    assert.deepEqual(calls.rows.map(row=>row.logical_call_id).sort(),
      chapters?['chapter-ch0001-v1','chapter-ch0003-v1',...(scenario==='retry'?['chapter-ch0001-retry-v1']:[]),
        ...(six?['chapter-ch0006-v1','chapter-ch0008-v1','chapter-ch0010-v1','chapter-ch0012-v1']:[])].sort():['file-authoring-v1']);
    for(const call of calls.rows){
      assert.equal(call.outcome,'completed');
      assert.equal(call.usage_status,'measured');
      assert.equal(Number(call.total_tokens),150);
    }
    if(scenario==='chapter'){
      const {rows}=await pool.query(`SELECT started_at, duration_ms FROM bb_model_call_attempt_runtime WHERE run_id=$1`,[runId]);
      const starts=rows.map(r=>new Date(r.started_at).getTime());
      const peak=Math.max(...starts.map(at=>rows.filter((r,i)=>starts[i]<=at&&at<starts[i]+Number(r.duration_ms)).length));
      assert.ok(peak>=2&&peak<=4,`measured CLI peak ${peak}`);
      t.diagnostic(`Synthetic CLI overlap: peak ${peak} across ${rows.length} chapters`);
    }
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
