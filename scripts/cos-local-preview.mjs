import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { spawn } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { resolve } from 'node:path';
import { Pool } from 'pg';

const source = process.env;
assert.equal(source.BB_STORAGE_PROVIDER, 'cos');
assert.equal(source.AZURE_STORAGE_CONNECTION_STRING || '', '');
assert.match(source.BB_COS_BUCKET || '', /^bb-cos-migration-app-test-[0-9]+$/);
assert.match(source.BB_COS_BACKUP_BUCKET || '', /^bb-cos-migration-backup-test-[0-9]+$/);
assert.notEqual(source.BB_COS_BUCKET, source.BB_COS_BACKUP_BUCKET);
assert.equal(source.BB_COS_REGION, 'ap-beijing');
assert.equal(source.BB_COS_LIVE_TEST_ACK, 'isolated-test-bucket');
assert.ok(source.BB_COS_SECRET_ID && source.BB_COS_SECRET_KEY);
const database = new URL(source.BB_TEST_DATABASE_URL);
assert.equal(database.hostname, '127.0.0.1');
assert.equal(database.pathname, '/bb_cos_it');
assert.equal(database.username, 'bb_cos_it');
assert.equal(database.password, 'synthetic-local-only');

const origin = 'http://127.0.0.1:5198';
const spool = resolve('.local', 'cos-preview-spool');
await mkdir(spool, { recursive: true });
const env = { ...source, DATABASE_URL: database.href, BB_ALLOWED_ORIGIN: origin,
  BB_TERMS_VERSION: 'cos-local-synthetic-preview', BB_DEPLOYMENT_TIER: 'local', BB_TRIAL_GUARD: 'off',
  BB_UPLOAD_SPOOL_DIR: spool, BB_PARSE_CACHE_OCR_VERSION: 'cos-local-ocr-disabled-v1',
  BB_PARSE_CACHE_BASIS_VERSION: 'cos-local-native-v1', BB_API_PROXY_TARGET: 'http://127.0.0.1:3028' };
const processes = [];
const start = (label, args, cwd, changes = {}) => {
  const child = spawn(process.execPath, args, { cwd, env: { ...env, ...changes }, windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'] });
  const record = { label, child, output: '' };
  for (const stream of [child.stdout, child.stderr]) stream.on('data', chunk => {
    record.output = (record.output + chunk).slice(-4096);
  });
  processes.push(record);
  return record;
};
const waitFor = async (label, check) => {
  for (let attempt = 0; attempt < 240; attempt++) {
    if (await check().catch(() => false)) return;
    const stopped = processes.find(p => p.child.exitCode !== null);
    if (stopped) throw new Error(`${stopped.label} exited: ${stopped.output.slice(-800)}`);
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error(`${label} did not become ready`);
};
const pool = new Pool({ connectionString: database.href, max: 1 });
try {
  start('API', ['apps/api/dist/server.js'], resolve('.'), { HOST: '127.0.0.1', PORT: '3028' });
  await waitFor('API', async () => {
    const response = await fetch('http://127.0.0.1:3028/health');
    return response.ok && (await response.json()).status === 'ok';
  });
  const workerStarted = new Date();
  const worker = start('worker', ['apps/worker/dist/runtime.js'], resolve('.'),
    { BB_WORKER_GROUP: 'cospreview', BB_WORKER_JOB_KINDS: 'parse', BB_WORKER_PARSE_SLOTS: '1' });
  await waitFor('worker heartbeat', async () => worker.output.includes('"kind":"started"') &&
    (await pool.query("SELECT count(*)::int n FROM bb_worker_heartbeats WHERE worker_id LIKE 'cospreview_%' AND started_at >= $1 AND stopped_at IS NULL",
      [workerStarted])).rows[0].n > 0);
  const confirmation = start('confirmation', ['scripts/cos-local-confirmation.mjs'], resolve('.'));
  await waitFor('upload confirmation', async () => confirmation.output.includes('consumer started'));
  start('web', ['../../node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5198', '--strictPort'],
    resolve('apps/web'));
  await waitFor('web and API proxy', async () => {
    const page = await fetch(origin);
    const terms = await fetch(`${origin}/api/v1/auth/agreement`);
    return page.ok && (await page.text()).includes('BondBuddy') && terms.ok &&
      (await terms.json()).terms_version === env.BB_TERMS_VERSION;
  });
  const username = `cospreview_${randomBytes(5).toString('hex')}`;
  const password = `Synthetic-${randomBytes(12).toString('hex')}`;
  const registered = await fetch(`${origin}/api/v1/auth/register`, { method: 'POST',
    headers: { 'content-type': 'application/json', origin },
    body: JSON.stringify({ username, password, accepted_terms_version: env.BB_TERMS_VERSION }) });
  if (registered.status !== 201) throw new Error(`Preview account creation failed: HTTP ${registered.status}`);
  process.stdout.write(`READY ${origin}\nUSERNAME ${username}\nPASSWORD ${password}\n`);
  await new Promise(resolve => {
    process.once('SIGINT', resolve);
    process.once('SIGTERM', resolve);
  });
} finally {
  for (const { child } of processes.reverse()) if (child.exitCode === null) child.kill('SIGTERM');
  await new Promise(resolve => setTimeout(resolve, 1200));
  for (const { child } of processes) if (child.exitCode === null) child.kill('SIGKILL');
  await pool.end();
}
