/** Host-only evidence. It records a capture attempt, never permission to send a model request. */
export const FILE_AUTHORING_CAPTURE_VERSION = 'file-authoring-recovery-capture-v1' as const;
/** Host call identities eligible for bounded workspace recovery. Also used by PostgreSQL scans. */
export const FILE_AUTHORING_RECOVERY_CALL_PATTERN = '^file-authoring-(v1|size-repair-[1-9][0-9]*|direct-(financial|table)-repair-v1)$';
const recoveryCall = new RegExp(FILE_AUTHORING_RECOVERY_CALL_PATTERN);
export function isFileAuthoringRecoveryCallId(value:unknown):value is string {
  return typeof value==='string' && value.length<=128 && recoveryCall.exec(value)?.[0]===value;
}
/**
 * [Phase 4/4] One attempt of one DocIR chapter. Several chapter calls share a job, so their outcomes
 * are settled per call (never by pausing or failing the job), within the same unknown-usage
 * disposition limits as the whole-document automatic retries.
 */
export const FILE_AUTHORING_CHAPTER_CALL_PATTERN = '^docir-c[0-9]{2}(?:-s[0-9]+)?-a[1-9][0-9]*$';
const chapterCall = new RegExp(FILE_AUTHORING_CHAPTER_CALL_PATTERN);
export function isFileAuthoringChapterCallId(value:unknown):value is string {
  return typeof value==='string' && value.length<=128 && chapterCall.exec(value)?.[0]===value;
}
/** The chapter of a chapter call (`docir-c05-a2` -> `docir-c05`). */
export const fileAuthoringChapterOf=(logicalCallId:string)=>logicalCallId.replace(/-a[1-9][0-9]*$/,'');
/** Unknown-usage dispositions allowed for chapter calls: per chapter and per run (with other file-authoring retries). */
export const FILE_AUTHORING_CHAPTER_DISPOSITIONS = {perChapter:2, perRun:6} as const;
export const FILE_AUTHORING_CAPTURE_FAILURES = ['capacity_exceeded','unsafe_workspace','input_conflict','storage_failed','capture_failed'] as const;
export type FileAuthoringCaptureFailure = typeof FILE_AUTHORING_CAPTURE_FAILURES[number];
export type FileAuthoringCaptureOutcome =
  | { state:'saved'; failure_code:null }
  | { state:'failed'; failure_code:FileAuthoringCaptureFailure };
export type FileAuthoringCapture = {
  version:typeof FILE_AUTHORING_CAPTURE_VERSION;
  owner_user_id:string; project_id:string; run_id:string; job_id:string;
  input_revision:number; input_hash:string; attempt_id:string; logical_call_id:string;
  prepared_at:string;
  /** Host deadline fixed by the first modern intent for this logical call. */
  deadline_at?:string;
  /** Original direct workspace window, recorded with its first deadline. Older captures only have prepared_at. */
  time_limit_ms?:number;
} & ({state:'prepared'; failure_code:null} | FileAuthoringCaptureOutcome);

/** Format validation only: an expired deadline remains valid durable evidence. */
export function isFileAuthoringDeadline(value:unknown):value is string {
  return typeof value==='string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString()===value;
}
