import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { evalPython } from './case-store.mjs';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const child = spawnSync(evalPython(), ['-B', ...process.argv.slice(2)], {
  cwd: root,
  env: { ...process.env, PYTHONUTF8: '1' },
  stdio: 'inherit',
  windowsHide: true,
});
if (child.error) process.stderr.write('EVAL_PYTHON_UNAVAILABLE\n');
process.exitCode = child.status ?? 1;
