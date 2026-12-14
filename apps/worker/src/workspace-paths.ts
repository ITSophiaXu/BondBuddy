import { lstat, readFile, realpath } from 'node:fs/promises';
import { isAbsolute, join, resolve, sep } from 'node:path';
import { WORKSPACE_MANIFEST, type SharedLinkManifest } from './run-workspace.js';

/**
 * Where an input named relative to a task cwd really lives.
 *
 * Old rule (kept for everything that is not a declared link): the file is inside cwd, no component is a link,
 * realpath equals the path. New rule for shared inputs: the first component is a link the HOST declared in
 * cwd/.workspace.json (cwd is read-only to the agent, so the agent cannot add or redirect a declaration);
 * the link must resolve exactly to its declared target inside a declared read root; every later component
 * is a real directory or a regular single-link file. Returns the real absolute path to read.
 */
export async function workspaceInputPath(cwd: string, name: string): Promise<string> {
  if (!name || isAbsolute(name) || name.includes('\\') || name.split('/').some(p => !p || p === '.' || p === '..'))
    throw Error('WORD_OUTPUT_UNSAFE');
  const parts = name.split('/');
  const declared = parts.length > 1 ? (await sharedLinks(cwd))?.[parts[0]] : undefined;
  let base = resolve(cwd), rest = parts;
  if (declared) {
    const link = join(cwd, parts[0]);
    const s = await lstat(link);
    // Node reports Windows junctions as symbolic links too.
    if (!s.isSymbolicLink() || await realpath(link) !== await realpath(declared)) throw Error('WORD_OUTPUT_UNSAFE');
    base = await realpath(declared);
    rest = parts.slice(1);
  }
  let current = base;
  for (const part of rest) {
    current = join(current, part);
    if ((await lstat(current)).isSymbolicLink()) throw Error('WORD_OUTPUT_UNSAFE');
  }
  if (await realpath(current) !== resolve(current)) throw Error('WORD_OUTPUT_UNSAFE');
  return current;
}

/** Declared links of a task cwd, or undefined when the cwd has no shared workspace (legacy layout). */
export async function sharedLinks(cwd: string): Promise<Record<string, string> | undefined> {
  const manifest = await readManifest(cwd);
  if (!manifest) return undefined;
  const roots = manifest.read_roots.map(r => resolve(r));
  const links: Record<string, string> = {};
  for (const [name, target] of Object.entries(manifest.links)) {
    if (!/^[A-Za-z0-9_-]+$/.test(name) || !isAbsolute(target)) throw Error('WORD_OUTPUT_UNSAFE');
    const t = resolve(target);
    if (!roots.some(r => t === r || t.startsWith(r + sep))) throw Error('WORD_OUTPUT_UNSAFE');
    links[name] = t;
  }
  return links;
}

export async function readManifest(cwd: string): Promise<SharedLinkManifest | undefined> {
  const path = join(cwd, WORKSPACE_MANIFEST);
  const s = await lstat(path).catch(() => undefined);
  if (!s) return undefined;
  if (!s.isFile() || s.isSymbolicLink() || s.nlink !== 1 || s.size > 64 * 1024) throw Error('WORD_OUTPUT_UNSAFE');
  const manifest = JSON.parse(await readFile(path, 'utf8')) as SharedLinkManifest;
  if (manifest?.version !== 'run-workspace-v1' || typeof manifest.links !== 'object' || !Array.isArray(manifest.read_roots)
    || manifest.read_roots.some(r => typeof r !== 'string' || !isAbsolute(r))) throw Error('WORD_OUTPUT_UNSAFE');
  return manifest;
}
