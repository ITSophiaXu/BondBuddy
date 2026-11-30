import { lstatSync, realpathSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';

function realLocation(path) {
  try {
    lstatSync(path);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    const parent = dirname(path);
    if (parent === path) throw error;
    return resolve(realLocation(parent), relative(parent, path));
  }
  return realpathSync.native(path);
}

export function evalHome(value = process.env.BB_EVAL_HOME) {
  if (!value || !isAbsolute(value)) throw new Error('EVAL_HOME_REQUIRED');
  return realLocation(resolve(value));
}

export function resolvePrivate(ref, home = evalHome()) {
  if (typeof ref !== 'string' || !ref.startsWith('private://')) throw new Error('PRIVATE_REF_INVALID');
  const parts = ref.slice('private://'.length).split('/');
  if (parts.some(part => !part || part === '.' || part === '..' || /[\\%:\x00-\x1f?#]/u.test(part))) {
    throw new Error('PRIVATE_REF_INVALID');
  }
  const root = evalHome(home);
  const file = realLocation(resolve(root, ...parts));
  const tail = relative(root, file);
  if (!tail || tail === '..' || tail.startsWith('..' + sep) || isAbsolute(tail)) {
    throw new Error('PRIVATE_REF_INVALID');
  }
  return file;
}

export function safeId(id) {
  if (typeof id !== 'string' || !/^[a-z0-9][a-z0-9._-]{0,95}$/u.test(id) || id.includes('..')) {
    throw new Error('EVAL_ID_INVALID');
  }
  return id;
}
