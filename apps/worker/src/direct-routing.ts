import type { StageContext } from './run-pipeline.js';

export function isBoundedWordResult(value:unknown):boolean {
  const result=value as {version?:string;summary?:{direct_authoring_version?:string;format_execution?:string}}|null;
  return result?.version==='codex-file-word-v1' && result.summary?.direct_authoring_version==='bounded-v1' &&
    result.summary?.format_execution==='bounded-v1';
}

/** Recovered stage data cannot pick another author or renderer for a pinned job. */
export function boundedWordRoute(ctx:StageContext):'ordinary'|'bounded'|'conflict'|'expired' {
  const jobType=ctx.lease?.jobType;
  const lease=ctx.lease?.checkpoint??{};
  const stages=ctx.checkpoint??{};
  const locked=ctx.values.get('input_lock') as {authoring_mode?:string;direct_authoring_version?:string;review_revision?:boolean}|undefined;
  const saved=stages.model_generation,storedLock=stages.input_lock;
  if(jobType!=='update_direct_bounded' && !Object.hasOwn(lease,'direct_deadline_at') &&
      locked?.direct_authoring_version===undefined && storedLock?.direct_authoring_version===undefined && !saved?.bounded_result &&
      !isBoundedWordResult(ctx.values.get('model_generation')))return 'ordinary';
  if(jobType!=='update_direct_bounded'||typeof lease.direct_deadline_at!=='string'||
      !Number.isFinite(Date.parse(lease.direct_deadline_at))||ctx.run.task_kind!=='update'||
      locked?.authoring_mode!=='unified_v1'||locked.direct_authoring_version!=='bounded-v1'||locked.review_revision||
      (storedLock && (storedLock.direct_authoring_version!=='bounded-v1'||storedLock.authoring_mode!=='unified_v1'))||
      Object.keys(lease).some(k=>k.startsWith('file_authoring_')||k==='word_pair_delivery_recovery')||
      Object.keys(stages).some(k=>/^(?:unified_v\d+_|review_revision_|file_authoring|direct_work_draft)/.test(k))||
      saved && !isBoundedWordResult(saved.bounded_result))return 'conflict';
  return Date.parse(lease.direct_deadline_at)<=Date.now()?'expired':'bounded';
}
