import { assertExecutionEvidenceLease } from '@bondbuddy/api/execution-evidence-lease';
import type { DirectDocxBudgetHistory } from '@bondbuddy/contracts';
import type { Pool, QueryConfig } from 'pg';
import {UsageAdmissionFailure,usageRequestBillable,USAGE_BILLING_POLICY,type UsageBillingSnapshot} from '@bondbuddy/contracts';
import {hasUsagePlatformFault,reserveUsageRequest,settleUsageRequest,frozenUsageCost} from '@bondbuddy/api/usage-billing';
import {usageRequestUpperBound} from './usage-billing.js';
import {digest} from '@bondbuddy/api/data';
import type {GatewayUsagePolicy} from './codex-adapter.js';
import {randomUUID} from 'node:crypto';
import { recordPotentialCall, type Lease } from '@bondbuddy/api/queue';
import { latestProviderAttempt, persistProviderResultObject, readCheckpointedProviderResult, recordModelAttemptRuntime, recordProviderCallObservation, type ModelAttemptRuntime, type ProviderCallIntent, type ProviderCallObservation, type ProviderResultReference, type ProviderResultValidator } from '@bondbuddy/api/provider-results';
import type { PrivateBlobs } from '@bondbuddy/api/provider-results';
import { recordCodexExecLog } from '@bondbuddy/api/exec-logs';
import type { ProbeJournal } from './deepseek-probe.js';
import type { CodexJournal, ModelExecutionConfigEvidence, ModelResultFailureEvidence, PriorAttempt } from './codex-adapter.js';
import { inputManifestHash } from '@bondbuddy/api/production-rule-pin';
import { Problem, transaction, run as getRun } from '@bondbuddy/api/data';
import { guardEvidenceWrite } from '@bondbuddy/api/evidence-gate';
import type { ModelGatewayRecord } from './model-gateway.js';

export class ModelResultStoreFailure extends Error {
  constructor(readonly substage:ModelResultFailureEvidence['substage'],readonly error_class:ModelResultFailureEvidence['error_class']) {
    super('RESULT_STORE_FAILED');
  }
}

// This is an internal worker seam. It never accepts a browser principal and is not
// installed by the production worker entry point until the live release gates pass.
export class DurableProbeJournal implements ProbeJournal {
  constructor(private readonly input: {
    pool: Pool;
    blobs: PrivateBlobs;
    lease: Lease;
    validateResult: ProviderResultValidator;
    modelProvider?:string;
    fileAuthoringRecoveryCapture?: boolean;
    fileAuthoringDeadlineAt?:()=>string|undefined;
  }) {}

  private assertLeaseIdentity(intent: ProviderCallIntent) {
    const {lease}=this.input;
    if (intent.owner_user_id!==lease.owner || intent.job_id!==lease.jobId || intent.run_id!==lease.runId || intent.trace_id!==lease.runId) throw new Error('PROVIDER_ATTEMPT_SCOPE_MISMATCH');
  }

  async recordIntent(intent: ProviderCallIntent): Promise<void> {
    this.assertLeaseIdentity(intent);
    const attemptId=await recordPotentialCall(this.input.pool,this.input.lease,intent.logical_call_id,intent.attempt_no,{callId:intent.call_id,modelId:intent.model_id,promptSnapshotId:intent.prompt_snapshot_ref,fileAuthoringRecoveryCapture:this.input.fileAuthoringRecoveryCapture===true,fileAuthoringDeadlineAt:this.input.fileAuthoringDeadlineAt?.()});
    if (attemptId!==intent.call_id) throw new Error('PROVIDER_ATTEMPT_ID_MISMATCH');
  }

  async storeResult(intent: ProviderCallIntent, bytes: Buffer, schemaVersion: string): Promise<ProviderResultReference> {
    this.assertLeaseIdentity(intent);
    let substage:ModelResultFailureEvidence['substage']='validate';
    let errorClass:ModelResultFailureEvidence['error_class']='unknown';
    try {
      return await persistProviderResultObject({blobs:this.input.blobs,intent,bytes,resultSchemaVersion:schemaVersion,validate:this.input.validateResult,
        onFailure:(stage,kind)=>{substage=stage;errorClass=kind;}});
    } catch {
      // Keep raw provider output and internal storage errors out of errors/logs.
      throw new ModelResultStoreFailure(substage,errorClass);
    }
  }

  async recordObservation(observation: ProviderCallObservation, options: {retryable?: boolean} = {}): Promise<void> {
    this.assertLeaseIdentity(observation);
    await recordProviderCallObservation(this.input.pool,this.input.blobs,observation,this.input.validateResult,{lease:this.input.lease,source:'provider',retryable:options.retryable===true});
  }
}

// #16 Codex adapter journal: adds #79 runtime rows and restart lookups to the probe journal.
export class CodexDurableJournal extends DurableProbeJournal implements CodexJournal {
  constructor(private readonly codexInput: ConstructorParameters<typeof DurableProbeJournal>[0]) { super(codexInput); }

  // Cancellation keeps its run/attempt/ledger states untouched. The just-stored
  // runtime and private log are diagnostics, not a late supplier observation.
  override async recordObservation(observation: ProviderCallObservation, options: {retryable?: boolean} = {}): Promise<void> {
    try { await super.recordObservation(observation, options); }
    catch (error) {
      if (observation.error_code === 'MODEL_CANCELLED' && observation.outcome === 'pending_reconcile') {
        const scope = await transaction(this.codexInput.pool, client =>
          assertExecutionEvidenceLease(client, this.codexInput.lease, observation, true));
        if (scope.cancelled) return;
      }
      throw error;
    }
  }

  private async usageSnapshot(){
    const {pool,lease}=this.codexInput;
    return (await pool.query('SELECT usage_snapshot FROM bb_credit_reservations WHERE owner_user_id=$1 AND run_id=$2 AND billing_policy=$3',[lease.owner,lease.runId,USAGE_BILLING_POLICY])).rows[0]?.usage_snapshot as UsageBillingSnapshot|undefined;
  }
  async gatewayUsagePolicy(intent:ProviderCallIntent):Promise<GatewayUsagePolicy|undefined>{
    const snapshot=await this.usageSnapshot();if(!snapshot)return;
    if(this.codexInput.modelProvider!==snapshot.rate.provider||intent.model_id!==snapshot.rate.model_id||!snapshot.request_limits)throw Error('MODEL_USAGE_RATE_IDENTITY_MISMATCH');
    return {maxOutputTokens:snapshot.request_limits.output_tokens,beforeDispatch:async request=>{
      const {pool,lease}=this.codexInput;
      const max=usageRequestUpperBound(snapshot,request.shape);
      const result=await transaction(pool,async c=>{
        const r=await getRun(c,lease.owner,lease.runId,true);
        const j=(await c.query('SELECT *,lease_until>clock_timestamp() AS lease_active FROM bb_jobs WHERE id=$1 AND owner_user_id=$2 AND run_id=$3 FOR UPDATE',[lease.jobId,lease.owner,lease.runId])).rows[0];
        if(r.project_id!==intent.project_id||!j||j.state!=='running'||j.lease_token!==lease.token||j.lease_active!==true)throw new UsageAdmissionFailure('lease_lost');
        if(j.user_pause_requested)throw new UsageAdmissionFailure('user_pause');
        if(j.credit_pause_requested)throw new UsageAdmissionFailure('credits');
        const disrupted=await hasUsagePlatformFault(c,lease.owner,lease.runId);
        const admission=await reserveUsageRequest(c,lease.owner,lease.runId,intent.call_id+':'+request.seq,max,usageRequestBillable(disrupted,intent.attempt_no,request.seq),snapshot.request_limits!.prepay_cost_units??max);
        if(!admission.admitted&&admission.reason==='credits')await c.query('UPDATE bb_jobs SET credit_pause_requested=true WHERE id=$1',[lease.jobId]);

        if(admission.admitted){const active=await c.query('SELECT 1 FROM bb_jobs WHERE id=$1 AND owner_user_id=$2 AND lease_token=$3 AND lease_until>clock_timestamp()',[lease.jobId,lease.owner,lease.token]);if(!active.rowCount)throw new UsageAdmissionFailure('lease_lost');}
        return admission;
      });
      if(!result.admitted)throw new UsageAdmissionFailure(result.reason==='credits'?'credits':result.reason==='task_budget'?'task_budget':result.reason==='platform_budget'?'platform_budget':'lease_lost');
    }};
  }
  async recordGatewayRequest(intent: ProviderCallIntent, record: ModelGatewayRecord): Promise<void> {
    const { pool, lease } = this.codexInput;
    if (intent.owner_user_id !== lease.owner || intent.job_id !== lease.jobId || intent.run_id !== lease.runId ||
      !Number.isSafeInteger(record.seq) || record.seq < 1) throw new Error('MODEL_HTTP_REQUEST_SCOPE_MISMATCH');
    const response = record.response;
    const usage = response?.usage;
    await pool.query({text:`INSERT INTO bb_model_http_request_usage
      (attempt_id,seq,owner_user_id,project_id,run_id,job_id,model_id,started_at,duration_ms,path,upstream_attempted,outcome,
       http_status,upstream_request_id,response_id,request_bytes,response_bytes,usage_parse,
       input_tokens,cached_input_tokens,output_tokens,reasoning_tokens,total_tokens,dispatched_at)
      VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21,$22,$23,$24)
      ON CONFLICT (attempt_id,seq) DO NOTHING`, values:
    [intent.call_id,record.seq,intent.owner_user_id,intent.project_id,intent.run_id,intent.job_id,intent.model_id,
      record.started_at,record.duration_ms,record.path,record.upstream_attempted===true,record.outcome,response?.status ?? null,
      response?.upstream_request_id ?? null,response?.response_id ?? null,record.request_bytes,
      response?.bytes ?? null,response?.parse ?? null,usage?.input_tokens ?? null,
      usage?.cached_input_tokens ?? null,usage?.output_tokens ?? null,usage?.reasoning_tokens ?? null,
      usage?.total_tokens ?? null,record.dispatched_at ?? null],query_timeout:5000} as QueryConfig);
    const snapshot=await this.usageSnapshot();
    if(snapshot){
      const priced=record.upstream_attempted&&record.dispatched_at&&record.response?.parse==='ok'&&record.response.status>=200&&record.response.status<300
        ?frozenUsageCost(snapshot,intent.model_id,record.dispatched_at,usage??null):null;
      await transaction(pool,c=>settleUsageRequest(c,lease.owner,lease.runId,intent.call_id+':'+record.seq,{cost_units:priced?.status==='priced'?priced.cost_units:null,fingerprint:digest(JSON.stringify(record))}));
    }
  }

  async recordResultFailure(intent:ProviderCallIntent,evidence:ModelResultFailureEvidence):Promise<void> {
    const {pool,lease}=this.codexInput;
    if(intent.owner_user_id!==lease.owner||intent.job_id!==lease.jobId||intent.run_id!==lease.runId)throw new Error('RESULT_DIAGNOSTIC_SCOPE_MISMATCH');
    await guardEvidenceWrite(pool,'model_result_failure_not_persisted',()=>pool.query(`INSERT INTO bb_model_result_failure_diagnostics
      (id,attempt_id,owner_user_id,project_id,run_id,job_id,logical_call_id,attempt_no,substage,error_class,error_code)
      SELECT $1,a.id,a.owner_user_id,r.project_id,r.id,a.job_id,a.logical_call_id,a.attempt_no,$2,$3,$4
      FROM bb_model_call_attempts a JOIN bb_jobs j ON j.id=a.job_id AND j.owner_user_id=a.owner_user_id
      JOIN bb_runs r ON r.id=j.run_id AND r.owner_user_id=j.owner_user_id
      WHERE a.id=$5 AND a.owner_user_id=$6 AND a.job_id=$7 AND a.logical_call_id=$8 AND a.attempt_no=$9 AND r.id=$10 AND r.project_id=$11
      ON CONFLICT(attempt_id,substage) DO NOTHING`,[randomUUID(),evidence.substage,evidence.error_class,evidence.error_code,
      intent.call_id,intent.owner_user_id,intent.job_id,intent.logical_call_id,intent.attempt_no,intent.run_id,intent.project_id]));
  }

  async recordExecutionConfig(intent:ProviderCallIntent,evidence:ModelExecutionConfigEvidence):Promise<void> {
    const {pool,lease}=this.codexInput;
    if(intent.owner_user_id!==lease.owner||intent.job_id!==lease.jobId||intent.run_id!==lease.runId||
      !Number.isSafeInteger(evidence.effective_timeout_ms)||evidence.effective_timeout_ms<1||
      Number.isNaN(Date.parse(evidence.timeout_deadline_at))||
      evidence.model_config_version!==intent.model_config_version||
      ![evidence.loaded_adapter_sha256,evidence.selected_config_sha256].every(v=>/^[a-f0-9]{64}$/.test(v)))throw new Error('Invalid model execution config evidence');
    await guardEvidenceWrite(pool,'model_execution_config_not_persisted',()=>transaction(pool,async client=>{
      const inserted=await client.query(`INSERT INTO bb_model_attempt_execution_configs
        (attempt_id,owner_user_id,project_id,run_id,job_id,logical_call_id,attempt_no,effective_timeout_ms,
         timeout_deadline_at,timeout_source,timeout_branch,model_config_version,loaded_adapter_sha256,
         selected_config_sha256,release_sha,overlay_sha256)
        SELECT a.id,a.owner_user_id,r.project_id,r.id,a.job_id,a.logical_call_id,a.attempt_no,$6,$7,$8,$9,$10,$11,$12,$13,$14
        FROM bb_model_call_attempts a JOIN bb_jobs j ON j.id=a.job_id AND j.owner_user_id=a.owner_user_id
        JOIN bb_runs r ON r.id=j.run_id AND r.owner_user_id=j.owner_user_id
        WHERE a.id=$1 AND a.owner_user_id=$2 AND a.job_id=$3 AND a.logical_call_id=$4 AND a.attempt_no=$5
          AND r.id=$15 AND r.project_id=$17 AND j.state='running' AND j.lease_token=$16 AND j.lease_until>clock_timestamp()
        ON CONFLICT(attempt_id) DO NOTHING`,[intent.call_id,intent.owner_user_id,intent.job_id,intent.logical_call_id,intent.attempt_no,
        evidence.effective_timeout_ms,evidence.timeout_deadline_at,evidence.timeout_source,evidence.timeout_branch,
        evidence.model_config_version,evidence.loaded_adapter_sha256,evidence.selected_config_sha256,
        evidence.release_sha,evidence.overlay_sha256,intent.run_id,lease.token,intent.project_id]);
      if(inserted.rowCount!==1)throw new Error('MODEL_EXECUTION_CONFIG_ALREADY_RECORDED_OR_LEASE_LOST');
    }));
  }

  async recordWebSearchEvents(intent: ProviderCallIntent, events: NonNullable<import('./codex-adapter.js').CodexProcessResult['web_search_events']>) {
    const { pool, lease } = this.codexInput;
    if (intent.owner_user_id !== lease.owner || intent.job_id !== lease.jobId || intent.run_id !== lease.runId) throw new Error('PROVIDER_ATTEMPT_SCOPE_MISMATCH');
    await guardEvidenceWrite(pool,'web_search_evidence_not_persisted',()=>transaction(pool,async client=>{
      // The evidence INSERT has a run foreign key. Take its run lock before the
      // job/attempt locks, matching renewal, cancellation and runtime evidence.
      const run=await getRun(client,lease.owner,lease.runId,true);
      if(run.project_id!==intent.project_id || ['failed','cancelled','rejected','succeeded','test_completed'].includes(run.state))
        throw new Problem(409,'CAPABILITY_NOT_READY','Web search evidence lease or attempt is no longer valid');
      const active=await client.query(`SELECT 1 FROM bb_jobs j JOIN bb_model_call_attempts a ON a.job_id=j.id AND a.owner_user_id=j.owner_user_id
        JOIN bb_runs r ON r.id=j.run_id AND r.owner_user_id=j.owner_user_id
        WHERE j.id=$1 AND j.owner_user_id=$2 AND j.run_id=$3 AND r.project_id=$4 AND j.lease_token=$5
        AND j.state='running' AND j.lease_until>now() AND r.state NOT IN ('failed','cancelled','rejected','succeeded','test_completed')
        AND a.id=$6 AND a.logical_call_id=$7 AND a.attempt_no=$8 FOR UPDATE OF j,a`,
      [intent.job_id,intent.owner_user_id,intent.run_id,intent.project_id,lease.token,intent.call_id,intent.logical_call_id,intent.attempt_no]);
      if(!active.rowCount)throw new Problem(409,'CAPABILITY_NOT_READY','Web search evidence lease or attempt is no longer valid');
      const hash=inputManifestHash(events);
      await client.query(`INSERT INTO bb_model_web_search_evidence(call_id,owner_user_id,project_id,run_id,job_id,logical_call_id,content_sha256,events)
        VALUES($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT(call_id) DO NOTHING`,
      [intent.call_id,intent.owner_user_id,intent.project_id,intent.run_id,intent.job_id,intent.logical_call_id,hash,JSON.stringify(events)]);
      const saved=(await client.query('SELECT content_sha256 FROM bb_model_web_search_evidence WHERE call_id=$1',[intent.call_id])).rows[0];
      if(saved?.content_sha256.trim()!==hash)throw new Problem(409,'IDEMPOTENCY_CONFLICT','Web search evidence cannot be replaced');
    }));
  }

  async priorDirectDocxBudget(intent: ProviderCallIntent): Promise<DirectDocxBudgetHistory> {
    const {rows:[row]} = await this.codexInput.pool.query(`SELECT
      COALESCE(SUM((direct_docx_budget->>'model_requests')::bigint),0) requests,
      COALESCE(SUM((direct_docx_budget->>'tool_calls')::bigint),0) calls,
      COALESCE(SUM((direct_docx_budget->>'tool_output_bytes')::bigint),0) bytes,
      COALESCE(SUM((direct_docx_budget->>'compactions')::bigint),0) compactions,
      COALESCE(BOOL_OR((direct_docx_budget->'crossings') ? 'time_warning'),false) warned
      FROM bb_model_call_attempt_runtime WHERE owner_user_id=$1 AND job_id=$2 AND run_id=$3
      AND attempt_id<>$4 AND direct_docx_budget IS NOT NULL`,
      [intent.owner_user_id,intent.job_id,intent.run_id,intent.call_id]);
    return {model_requests:Number(row.requests),tool_calls:Number(row.calls),tool_output_bytes:Number(row.bytes),
      compactions:Number(row.compactions),time_warned:row.warned};
  }
  async recordRuntime(intent: ProviderCallIntent, runtime: ModelAttemptRuntime): Promise<void> {
    await recordModelAttemptRuntime(this.codexInput.pool,this.codexInput.lease,intent,runtime);
  }

  async storeExecLog(intent: ProviderCallIntent, bytes: Buffer, meta: { truncated: boolean }): Promise<void> {
    await recordCodexExecLog(this.codexInput.pool,this.codexInput.blobs,this.codexInput.lease,intent,bytes,meta);
  }

  async latestAttempt(logicalCallId: string): Promise<PriorAttempt | null> {
    const row=await latestProviderAttempt(this.codexInput.pool,this.codexInput.lease,logicalCallId);
    return row?{call_id:row.call_id,attempt_no:row.attempt_no,status:row.status,observed:row.observed,operator_retry:row.operator_retry}:null;
  }

  async readCompleted(logicalCallId: string, attemptNo: number) {
    try {
      const result=await readCheckpointedProviderResult({pool:this.codexInput.pool,blobs:this.codexInput.blobs,lease:this.codexInput.lease,logicalCallId,attemptNo,validateResult:this.codexInput.validateResult});
      return result?{value:result.value,result_sha256:result.result_sha256}:null;
    } catch { return null; }
  }
}
