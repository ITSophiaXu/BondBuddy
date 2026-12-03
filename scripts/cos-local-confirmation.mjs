import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';
import { Pool } from 'pg';
import { privateBlobsFromEnv } from '../apps/api/dist/storage-provider.js';
import { runUploadConfirmationOnce } from '../apps/api/dist/upload-confirmation.js';

const env = process.env;
const database = new URL(env.DATABASE_URL);
assert.equal(database.hostname, '127.0.0.1');
assert.equal(database.pathname, '/bb_cos_it');
assert.equal(database.username, 'bb_cos_it');
assert.equal(database.password, 'synthetic-local-only');
assert.equal(env.BB_STORAGE_PROVIDER, 'cos');
assert.match(env.BB_COS_BUCKET || '', /^bb-cos-migration-app-test-[0-9]+$/);
assert.equal(env.BB_COS_LIVE_TEST_ACK, 'isolated-test-bucket');
const blobs = privateBlobsFromEnv(env);
assert.ok(blobs);
const pool = new Pool({ connectionString: database.href, max: 3 });
let stopping = false;
process.on('SIGTERM', () => { stopping = true; });
process.on('SIGINT', () => { stopping = true; });
process.stdout.write('isolated upload confirmation consumer started\n');
try {
  while (!stopping) {
    const outcome = await runUploadConfirmationOnce(pool, blobs);
    if (outcome !== 'idle') process.stdout.write(`upload confirmation: ${outcome}\n`);
    if (outcome === 'idle' || outcome === 'retry') await delay(500);
  }
} finally { await pool.end(); }
