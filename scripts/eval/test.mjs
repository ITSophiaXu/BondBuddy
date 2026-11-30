import { readdirSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { checkNoPrivateData } from './check-no-private-data.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const directory = join(root, 'scripts', 'eval');
const js = [], py = new Set();
function discover(dir) {
  for (const entry of readdirSync(dir, {withFileTypes: true})) {
    const path = join(dir, entry.name);
    if (entry.isDirectory() && entry.name !== '__pycache__') discover(path);
    if (entry.isFile() && entry.name.endsWith('.test.mjs')) js.push(path);
    if (entry.isFile() && /^test_.*\.py$/u.test(entry.name)) py.add(dirname(path));
  }
}
discover(directory);
const env = { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONUTF8: '1' };
delete env.BB_EVAL_HOME;
delete env.BB_EVAL_CASES_DIR;
if (env.BB_EVAL_SYNTHETIC_TMP) {
  for (const key of ['TEMP', 'TMP', 'TMPDIR']) env[key] = env.BB_EVAL_SYNTHETIC_TMP;
}
const python = env.BB_EVAL_PYTHON || env.BONDBUDDY_TEST_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
function run(bin, args) {
  const result = spawnSync(bin, args, {cwd: root, env, stdio: 'inherit'});
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}
if (!js.length || !py.size) throw new Error('EVAL_TEST_DISCOVERY_EMPTY');
run(process.execPath, ['--test', ...js.sort()]);
for (const dir of [...py].sort()) {
  run(python, ['-m','unittest','discover','-v','-s', relative(root, dir).split(sep).join('/'), '-p','test_*.py']);
}
await checkNoPrivateData(directory, null);
