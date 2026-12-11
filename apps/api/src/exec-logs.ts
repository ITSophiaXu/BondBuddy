import { assertExecutionEvidenceLease } from './execution-evidence-lease.js';
import type { Pool, PoolClient } from 'pg';
import { digest, missing, Problem, transaction, type PrivateBlobs } from './data.js';
import type { Lease } from './queue.js';
import type { ProviderCallIntent } from './provider-results.js';

// #448: private per-attempt Codex execution evidence. The adapter bounds the capture;
// this module only stores it in private Blob storage and records the immutable reference.
export const CODEX_EXEC_LOG_MAX_BYTES = 20 * 1024 * 1024;
export const CODEX_EXEC_LOG_MEDIA_TYPE = 'text/plain; charset=utf-8';
const safeId = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value);

/** Content-addressed new evidence; legacy references remain readable at their stored key. */
export function codexExecLogObjectKey(intent: ProviderCallIntent, sha256?: string): string {
  if (!safeId(intent.owner_user_id) || !safeId(intent.project_id) || !safeId(intent.run_id) || !safeId(intent.call_id)) throw new Error('Invalid exec log identity');
  if (sha256 !== undefined && !/^[a-f0-9]{64}$/.test(sha256)) throw new Error('Invalid exec log hash');
  return `users/${intent.owner_user_id}/projects/${intent.project_id}/runs/${intent.run_id}/attempts/${intent.call_id}/${sha256 ? `exec-${sha256}.log` : 'exec.log'}`;
}

export type CodexExecLogMeta = { truncated: boolean };

/** Persist one bounded attempt log and its immutable database reference under the active lease or its bound cancellation grace. */
export async function recordCodexExecLog(pool: Pool, blobs: PrivateBlobs, lease: Lease, intent: ProviderCallIntent, bytes: Buffer, meta: CodexExecLogMeta) {
  if (!Buffer.isBuffer(bytes) || bytes.length > CODEX_EXEC_LOG_MAX_BYTES || typeof meta.truncated !== 'boolean') throw new Error('Invalid codex exec log');
  if (lease.owner !== intent.owner_user_id || lease.jobId !== intent.job_id || lease.runId !== intent.run_id) throw missing();
  const copy = Buffer.from(bytes);
  const sha256 = digest(copy);
  const objectKey = codexExecLogObjectKey(intent, sha256);
  // Check before upload and again under cancellation's lock order. A bound cancelled
  // attempt may append diagnostics only; stale/unbound attempts still fail closed.
  await assertExecutionEvidenceLease(pool, lease, intent);
  const prior = (await pool.query('SELECT object_key,sha256,byte_size,truncated FROM bb_codex_exec_logs WHERE attempt_id=$1 AND owner_user_id=$2',
    [intent.call_id, lease.owner])).rows[0];
  if (prior) {
    if (String(prior.sha256).trim() !== sha256 || Number(prior.byte_size) !== copy.length || prior.truncated !== meta.truncated)
      throw new Problem(409, 'IDEMPOTENCY_CONFLICT', 'Codex exec log already has different evidence');
    return { idempotent: true, object_key: prior.object_key, sha256, byte_size: copy.length, truncated: meta.truncated };
  }
  await blobs.put(objectKey, copy, CODEX_EXEC_LOG_MEDIA_TYPE);
  const stored = await blobs.get(objectKey);
  if (stored.length !== copy.length || digest(stored) !== sha256) throw new Problem(409, 'CAPABILITY_NOT_READY', 'Codex exec log Blob verification failed');
  return transaction(pool, async client => {
    await assertExecutionEvidenceLease(client, lease, intent, true);
    const existing = (await client.query('SELECT object_key,sha256,byte_size,truncated FROM bb_codex_exec_logs WHERE attempt_id=$1', [intent.call_id])).rows[0];
    if (existing) {
      const same = existing.object_key === objectKey && existing.sha256.trim() === sha256 && Number(existing.byte_size) === copy.length && existing.truncated === meta.truncated;
      if (!same) throw new Problem(409, 'IDEMPOTENCY_CONFLICT', 'Codex exec log already has different evidence');
      return { idempotent: true, object_key: objectKey, sha256, byte_size: copy.length, truncated: meta.truncated };
    }
    await client.query(`INSERT INTO bb_codex_exec_logs(attempt_id,owner_user_id,project_id,run_id,job_id,logical_call_id,attempt_no,object_key,sha256,byte_size,truncated)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)`,
      [intent.call_id, intent.owner_user_id, intent.project_id, intent.run_id, intent.job_id, intent.logical_call_id, intent.attempt_no,
        objectKey, sha256, copy.length, meta.truncated]);
    return { idempotent: false, object_key: objectKey, sha256, byte_size: copy.length, truncated: meta.truncated };
  });
}

export type CodexExecLogRow = {
  attempt_id: string;
  owner_user_id: string;
  project_id: string;
  run_id: string;
  object_key: string;
  sha256: string;
  byte_size: number;
  truncated: boolean;
  channel: string | null;
  created_at: Date | string;
};

/** Read one owned log reference. Authorization and auditing stay with the admin route. */
export async function codexExecLogRow(pool: Pool | PoolClient, attemptId: string): Promise<CodexExecLogRow | null> {
  if (!safeId(attemptId)) return null;
  const row = (await pool.query(`SELECT l.attempt_id,l.owner_user_id,l.project_id,l.run_id,l.object_key,l.sha256,l.byte_size,l.truncated,l.created_at,r.channel
    FROM bb_codex_exec_logs l
    JOIN bb_runs r ON r.owner_user_id=l.owner_user_id AND r.id=l.run_id
    WHERE l.attempt_id=$1`, [attemptId])).rows[0];
  if (!row) return null;
  return { ...row, sha256: String(row.sha256).trim(), byte_size: Number(row.byte_size), truncated: row.truncated === true };
}
