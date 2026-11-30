import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdir, readFile, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { sha256 } from './hash.mjs';
import { evalHome, resolvePrivate, safeId } from './paths.mjs';
import { assertValid, loadSchema } from './schema.mjs';

const defaultCaseDir = fileURLToPath(new URL('../cases/update/', import.meta.url));

export function caseDirectory(value) {
  return resolve(value || process.env.BB_EVAL_CASES_DIR || defaultCaseDir);
}

export function evalPython() {
  return process.env.BB_EVAL_PYTHON || process.env.BONDBUDDY_TEST_PYTHON ||
    process.env.BONDBUDDY_WORD_PYTHON || process.env.BB_PYTHON ||
    (process.platform === 'win32' ? 'python' : 'python3');
}

export async function atomicWriteJson(path, data) {
  await mkdir(dirname(path), { recursive: true, mode: 0o700 });
  const tmp = join(dirname(path), '.tmp-' + randomUUID());
  try {
    await writeFile(tmp, JSON.stringify(data, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
    await rename(tmp, path);
  } finally {
    await rm(tmp, { force: true });
  }
}

export async function withCaseLock(caseDir, id, action, home = evalHome()) {
  safeId(id);
  await mkdir(caseDir, { recursive: true, mode: 0o700 });
  let registry = await realpath(caseDir);
  if (process.platform === 'win32') registry = registry.toLowerCase();
  const lock = resolvePrivate('private://locks/' + sha256(registry + '\0' + id) + '.lock', home);
  await mkdir(dirname(lock), { recursive: true, mode: 0o700 });
  const child = spawn(evalPython(), ['-B', fileURLToPath(new URL('case_lock.py', import.meta.url)), lock], {
    stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true,
  });
  const closed = new Promise((resolveExit) => child.once('close', resolveExit));
  try {
    await new Promise((ready, reject) => {
      child.once('error', () => reject(new Error('EVAL_CASE_LOCK_FAILED')));
      child.once('exit', () => reject(new Error('EVAL_CASE_LOCK_FAILED')));
      let output = '';
      child.stdout.on('data', chunk => {
        output += chunk.toString('utf8');
        if (output.includes('\n')) {
          if (output.trim() === 'locked') ready();
          else reject(new Error('EVAL_CASE_LOCK_FAILED'));
        }
      });
    });
    return await action();
  } finally {
    child.stdin.end();
    await closed;
  }
}

export async function updateCaseField(caseDir, id, field, value, home = evalHome()) {
  if (!['core_metrics', 'expected_changes'].includes(field)) throw new Error('EVAL_CASE_FIELD_INVALID');
  return withCaseLock(caseDir, id, async () => {
    const path = join(caseDir, id + '.json');
    const previous = JSON.parse(await readFile(path, 'utf8'));
    if (previous.case_id !== id) throw new Error('EVAL_CASE_ID_MISMATCH');
    const updated = assertValid(loadSchema('eval-case-v1'), { ...previous, [field]: value });
    await atomicWriteJson(path, updated);
    return updated;
  }, home);
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const { values } = parseArgs({ options: {
      'case-dir': { type: 'string' }, 'case': { type: 'string' }, field: { type: 'string' },
    } });
    const input = [];
    for await (const chunk of process.stdin) input.push(chunk);
    const value = JSON.parse(Buffer.concat(input).toString('utf8'));
    await updateCaseField(caseDirectory(values['case-dir']), values.case, values.field, value);
    process.stdout.write(JSON.stringify({ case_id: values.case, field: values.field }) + '\n');
  } catch (error) {
    process.stderr.write((/^EVAL_[A-Z_]+$/u.test(error.message) ? error.message : 'EVAL_CASE_UPDATE_FAILED') + '\n');
    process.exitCode = 1;
  }
}
