import { readFile, readdir, stat } from 'node:fs/promises';
import { extname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { hashFile } from './lib/hash.mjs';
import { validate, loadSchema } from './lib/schema.mjs';

const here = fileURLToPath(new URL('.', import.meta.url));
const restricted = new Set(['.docx','.doc','.xlsx','.xls','.pdf','.zip','.docm','.xlsm']);

async function* filesIn(dir) {
  for (const entry of await readdir(dir, {withFileTypes: true})) {
    const path = join(dir, entry.name);
    if (entry.isSymbolicLink()) throw new Error('EVAL_PRIVATE_SYMLINK');
    if (entry.isDirectory()) yield* filesIn(path);
    else if (entry.isFile()) yield path;
  }
}

async function manifestHashes(home) {
  const hashes = new Set();
  if (!home) return hashes;
  for (const directory of [join(home, 'manifests'), join(home, 'holdout', 'manifests')]) {
    try { await stat(directory); } catch (e) { if (e.code === 'ENOENT') continue; throw e; }
    for await (const file of filesIn(directory)) {
      if (extname(file) !== '.json') continue;
      const contents = JSON.parse(await readFile(file, 'utf8'));
      function collect(value) {
        if (typeof value === 'string' && /^[a-f0-9]{64}$/iu.test(value)) hashes.add(value.toLowerCase());
        else if (value && typeof value === 'object') {
          for (const [key, nested] of Object.entries(value)) {
            if (/^[a-f0-9]{64}$/iu.test(key)) hashes.add(key.toLowerCase());
            collect(nested);
          }
        }
      }
      collect(contents);
    }
  }
  return hashes;
}

export async function checkNoPrivateData(directory = here, home = process.env.BB_EVAL_HOME) {
  const hashes = await manifestHashes(home);
  let count = 0;
  for await (const path of filesIn(directory)) {
    const name = relative(directory, path).split(sep).join('/');
    if (name.split('/').includes('__pycache__') || name.endsWith('.pyc')) continue;
    if (restricted.has(extname(path).toLowerCase())) throw new Error('EVAL_PRIVATE_BINARY');
    if (hashes.size && hashes.has(await hashFile(path))) throw new Error('EVAL_PRIVATE_HASH');
    if (name.startsWith('cases/') && name.endsWith('.json')) {
      let ok = false;
      try { ok = validate(loadSchema('eval-case-v1'), JSON.parse(await readFile(path, 'utf8'))).length === 0; } catch {}
      if (!ok) throw new Error('EVAL_PRIVATE_CASE');
    }
    count++;
  }
  return count;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const count = await checkNoPrivateData();
    process.stdout.write('Private data guard passed (' + count + ' files).\n');
  } catch (error) {
    process.stderr.write((/^EVAL_[A-Z_]+$/u.test(error.message) ? error.message : 'EVAL_GUARD_FAILED') + '\n');
    process.exitCode = 1;
  }
}
