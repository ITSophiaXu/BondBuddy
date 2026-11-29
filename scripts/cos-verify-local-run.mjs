import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { Pool } from 'pg';
import { privateBlobsFromEnv } from '../apps/api/dist/storage-provider.js';

const runId = process.argv[2];
assert.match(runId ?? '', /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i, 'A run UUID is required');
const env = process.env;
assert.equal(env.BB_STORAGE_PROVIDER, 'cos');
assert.equal(env.AZURE_STORAGE_CONNECTION_STRING || '', '');
assert.equal(env.BB_COS_REGION, 'ap-beijing');
assert.match(env.BB_COS_BUCKET ?? '', /^bb-cos-migration-app-test-[0-9]+$/);
assert.equal(env.BB_COS_LIVE_TEST_ACK, 'isolated-test-bucket');
const database = new URL(env.BB_TEST_DATABASE_URL ?? '');
assert.equal(database.hostname, '127.0.0.1');
assert.equal(database.pathname, '/bb_cos_it');
assert.equal(database.username, 'bb_cos_it');

const pool = new Pool({ connectionString: database.href, max: 1 });
const blobs = privateBlobsFromEnv(env);
assert.ok(blobs);
async function verify(row) {
  const bytes = await blobs.getIfExists(row.object_key);
  assert.ok(bytes, `COS object missing: ${row.object_key}`);
  const digest = createHash('sha256').update(bytes).digest('hex');
  assert.equal(digest, row.sha256.trim(), `COS digest mismatch: ${row.object_key}`);
  if (row.byte_size != null) assert.equal(bytes.length, Number(row.byte_size), `COS size mismatch: ${row.object_key}`);
  return { object_key: row.object_key, bytes: bytes.length, sha256: digest, docx: bytes.subarray(0, 2).toString() === 'PK' };
}
try {
  const run = await pool.query('SELECT owner_user_id,project_id,state,artifact_id FROM bb_runs WHERE id=$1', [runId]);
  assert.equal(run.rows.length, 1, 'Run not found in isolated test database');
  const { owner_user_id: owner, state } = run.rows[0];
  const materials = await pool.query(`SELECT m.object_key,m.sha256,m.byte_size,
      jsonb_array_length(i.material_versions) AS pinned_count
    FROM bb_runs r JOIN bb_input_revisions i ON i.owner_user_id=r.owner_user_id
      AND i.project_id=r.project_id AND i.revision=r.input_revision
    CROSS JOIN LATERAL jsonb_array_elements(i.material_versions) AS pin
    JOIN bb_material_versions m ON m.owner_user_id=r.owner_user_id AND m.project_id=r.project_id
      AND m.id=pin->>'material_id' AND m.version=(pin->>'material_version')::int
    WHERE r.id=$1 AND r.owner_user_id=$2 ORDER BY m.object_key`, [runId, owner]);
  assert.ok(materials.rows.length > 0, 'No persisted input materials');
  assert.equal(materials.rows.length, Number(materials.rows[0].pinned_count), 'Pinned material version is missing');
  for (const row of materials.rows) await verify(row);

  const artifacts = await pool.query(`SELECT a.id,a.object_key,a.sha256,a.media_type,a.quality_status,a.delivery_status,
      e.delivery_code,e.readback_sha256,e.readback_byte_size
    FROM bb_artifact_versions a LEFT JOIN bb_word_delivery_evidence e ON e.id=a.word_delivery_evidence_id
    WHERE a.owner_user_id=$1 AND a.run_id=$2 AND a.delivery_status='available'
    ORDER BY a.created_at`, [owner, runId]);
  assert.equal(state, 'succeeded', `Run state is ${state}; artifacts are not final`);
  assert.equal(artifacts.rows.length, 2, 'Expected tracked and clean Word artifacts');
  const outputs = [];
  for (const row of artifacts.rows) {
    assert.equal(row.media_type, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document');
    assert.equal(row.quality_status, 'passed');
    assert.equal(row.delivery_status, 'available');
    assert.equal(row.delivery_code, 'readback_verified');
    const result = await verify(row);
    assert.ok(result.docx, `Word ZIP signature missing: ${row.id}`);
    assert.equal(result.sha256, row.readback_sha256?.trim());
    assert.equal(result.bytes, Number(row.readback_byte_size));
    outputs.push({ artifact_id: row.id, ...result });
  }
  assert.ok(outputs.some(row => row.artifact_id === run.rows[0].artifact_id), 'Run delivery artifact is missing');
  console.log(JSON.stringify({ run_id: runId, state, materials_verified: materials.rows.length, artifacts_verified: outputs }, null, 2));
} finally {
  await pool.end();
}
