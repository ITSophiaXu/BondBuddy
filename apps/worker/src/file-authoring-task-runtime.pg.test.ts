import assert from 'node:assert/strict';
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
import {inputLockStage,materialsReadyStage,runPipelineOnce} from './run-pipeline.js';
import {isolatedTestDatabase} from './test-database.js';

const connection=process.env.BB_TEST_AZURITE_CONNECTION_STRING;
const enabled=process.platform==='linux'&&!!connection&&!!process.env.BONDBUDDY_TEST_CODEX_SANDBOX&&!!process.env.BB_TEST_DATABASE_URL;

test('synthetic direct update: API → leased task → measured fake CLI → host-rendered revision → authorized download',
  {skip:!enabled,timeout:180000},async t=>{
    const pool=new Pool({connectionString:await isolatedTestDatabase(undefined,'task-runtime')});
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
    const audit=await uploadSyntheticAudit(app,id),reference=await uploadSyntheticReference(app,id);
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
    const generation=fileAuthoringStage({config});
    const delivery=fileAuthoringDeliveryStage({model:()=>assert.fail('Unexpected repair in synthetic single-call update')});
    let replays=0;
    const status=await runPipelineOnce({pool,blobs,runKinds:['update_direct'],stages:[inputLockStage,materialsReadyStage,generation,
      {...delivery,run:async ctx=>{
        const saved=ctx.values.get('model_generation');
        assert.ok(validFileResult(saved,ctx));
        assert.equal(saved.summary.format_execution,'direct-docx-v1');
        assert.ok(saved.files['financial-plan.json']);
        assert.equal(saved.files['clean.docx'],undefined);
        const replay=await generation.run(ctx);
        assert.equal(replay.kind,'done');
        assert.deepEqual(replay.value,saved);
        replays++;
        const result=await delivery.run(ctx);
        assert.equal(result.kind,'deliver');
        assert.equal(result.deliveryPolicy,'generated_revision_v1');
        assert.equal(result.cleanBytes,undefined);
        assert.notEqual(digest(result.bytes),saved.files['baseline.docx'].sha256);
        return result;
      }}],onUnexpectedError:error=>assert.fail(JSON.stringify(error))});
    assert.equal(status,'succeeded');
    assert.equal(replays,1);
    const calls=await pool.query('SELECT logical_call_id,outcome,usage_status,total_tokens FROM bb_provider_call_observations WHERE run_id=$1',[runId]);
    assert.equal(calls.rowCount,1);
    assert.equal(calls.rows[0].logical_call_id,'file-authoring-v1');
    assert.equal(calls.rows[0].outcome,'completed');
    assert.equal(calls.rows[0].usage_status,'measured');
    assert.equal(Number(calls.rows[0].total_tokens),150);
    const run=(await get(`/api/v1/runs/${runId}`)).json();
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
