import type { Pool, PoolClient } from 'pg';
import { digest, missing, Problem } from './data.js';
import type { Lease } from './queue.js';
import type { ProviderCallIntent } from './provider-results.js';

export const CANCELLED_EVIDENCE_GRACE_MS = 10 * 60 * 1000;
export const executionEvidenceLeaseHash = (token: string) => digest(`codex-evidence-lease-v1\n${token}`);
const terminal = new Set(['succeeded', 'test_completed', 'failed', 'cancelled', 'rejected']);

/** Diagnostic bytes/runtime only. Never authorizes a call, result, observation or state change.
 * Transaction callers take the same run -> job -> attempt locks as cancellation.
 */
export async function assertExecutionEvidenceLease(db: Pool | PoolClient, lease: Lease, intent: ProviderCallIntent, lock = false) {
  if (lease.owner !== intent.owner_user_id || lease.jobId !== intent.job_id || lease.runId !== intent.run_id) throw missing();
  let r, j, a;
  if (!lock) {
    // One snapshot: cancellation can commit between separate preflight SELECTs.
    const row=(await db.query(`SELECT r.project_id,r.state AS run_state,j.state AS job_state,j.lease_token,j.lease_until,j.attempts,
      j.updated_at > clock_timestamp()-($6::integer*interval '1 millisecond') AS in_cancel_grace,
      a.evidence_lease_sha256,a.evidence_job_attempt
      FROM bb_runs r JOIN bb_jobs j ON j.owner_user_id=r.owner_user_id AND j.run_id=r.id
      JOIN bb_model_call_attempts a ON a.owner_user_id=j.owner_user_id AND a.job_id=j.id
      WHERE r.owner_user_id=$1 AND r.id=$2 AND j.id=$3 AND a.id=$4 AND a.logical_call_id=$5 AND a.attempt_no=$7`,
      [lease.owner,lease.runId,lease.jobId,intent.call_id,intent.logical_call_id,CANCELLED_EVIDENCE_GRACE_MS,intent.attempt_no])).rows[0];
    if (!row) throw missing();
    r={project_id:row.project_id,state:row.run_state};j={...row,state:row.job_state};a=row;
  } else {
    r=(await db.query('SELECT project_id,state FROM bb_runs WHERE owner_user_id=$1 AND id=$2 FOR UPDATE',
      [lease.owner,lease.runId])).rows[0];
    j=(await db.query(`SELECT state,lease_token,lease_until,attempts,
      updated_at > clock_timestamp()-($4::integer*interval '1 millisecond') AS in_cancel_grace
      FROM bb_jobs WHERE owner_user_id=$1 AND id=$2 AND run_id=$3 FOR UPDATE`,
      [lease.owner,lease.jobId,lease.runId,CANCELLED_EVIDENCE_GRACE_MS])).rows[0];
    a=(await db.query(`SELECT evidence_lease_sha256,evidence_job_attempt FROM bb_model_call_attempts
      WHERE id=$1 AND owner_user_id=$2 AND job_id=$3 AND logical_call_id=$4 AND attempt_no=$5 FOR UPDATE`,
      [intent.call_id,intent.owner_user_id,intent.job_id,intent.logical_call_id,intent.attempt_no])).rows[0];
  }
  if (!r || r.project_id !== intent.project_id || !j || !a) throw missing();
  const bound = a.evidence_lease_sha256?.trim() === executionEvidenceLeaseHash(lease.token) &&
    Number(a.evidence_job_attempt) === Number(j.attempts);
  // Legacy attempts retain their original active-lease behavior, but cannot finalize after cancellation.
  const active = !terminal.has(r.state) && j.state === 'running' && j.lease_token === lease.token &&
    j.lease_until && new Date(j.lease_until).getTime() > Date.now() && (a.evidence_lease_sha256 === null || bound);
  if (active) return { cancelled: false };
  if (r.state === 'cancelled' && j.state === 'cancelled' && j.lease_token === null && j.lease_until === null &&
      j.in_cancel_grace === true && bound) return { cancelled: true };
  throw new Problem(409, 'CAPABILITY_NOT_READY', 'Execution evidence lease is no longer valid');
}
