import { chmodSync, readdirSync, rmSync, lstatSync } from 'node:fs';
import { chmod, lstat, mkdir, mkdtemp, readdir, rename, rm, stat, symlink, writeFile } from 'node:fs/promises';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { digest, readBlobToFile } from '@bondbuddy/api/data';
import type { StageContext } from './run-pipeline.js';

/**
 * One run, one workspace (docs/architecture/file-authoring-workspace.md):
 *
 *   <base>/run-<random>/
 *     shared/      immutable inputs, written once per run lease and read by every task
 *       materials/  knowledge/  financial/     files 0400, directories 0500 while idle
 *       .read-probe                            lets the sandbox self-test prove shared/ is readable
 *     host/        host-only: frozen financial plan, download staging (never readable by the agent)
 *     tasks/       one attempt directory per model call: attempt-<id>/cwd (agent) + attempt-<id>/home (Codex)
 *
 * Tasks never copy or move inputs. The host links cwd/materials and cwd/knowledge to shared/ and declares
 * the links in cwd/.workspace.json; path checks (workspace-paths.ts, workspace_paths.py) accept an input only
 * when it resolves through such a declared link into shared/. The Codex permission profile grants shared/
 * read-only, so several tasks can read the same bytes at the same time and none of them can change them.
 *
 * The workspace belongs to one run lease: a new lease (another worker, a restart) starts cold.
 */
export const WORKSPACE_MANIFEST = '.workspace.json';
export const SHARED_LINKS = ['materials', 'knowledge'] as const;
const READ_PROBE = '.read-probe';

/** Roots created by this process; removed on exit and never swept while alive. */
const live = new Set<string>();
let exitHook = false;

function makeWritable(path: string) {
  try {
    const s = lstatSync(path);
    if (s.isSymbolicLink()) return;
    if (s.isDirectory()) {
      chmodSync(path, 0o700);
      for (const name of readdirSync(path)) makeWritable(join(path, name));
    }
  } catch { /* already gone */ }
}
/** Read-only directories cannot be unlinked from; reopen them before removing the tree. */
export function removeTreeSync(path: string) {
  makeWritable(path);
  rmSync(path, { recursive: true, force: true });
}

export type SharedLinkManifest = {
  version: 'run-workspace-v1';
  links: Record<string, string>;
  read_roots: string[];
  material_index?: string;
};

export class RunWorkspace {
  private root?: string;
  private binding?: string;
  private readonly files = new Map<string, string>();      // shared-relative path -> sha256
  private writes: Promise<unknown> = Promise.resolve();      // serialises writes into shared/
  private financial?: Promise<{ plan: Buffer; index?: string }>;
  private disposed = false;

  /** `base` may be fixed later by the first stage that knows its staging root (run-pipeline creates it early). */
  constructor(private base?: string) {}

  get rootPath() { return this.root; }
  get shared() { return this.root ? join(this.root, 'shared') : undefined; }
  get host() { return this.root ? join(this.root, 'host') : undefined; }

  /** Create (once) and bind to this lease and locked input; a different run or input never reuses it. */
  async open(ctx: StageContext, base?: string): Promise<string> {
    if (this.disposed) throw Error('AUTHORING_WORKSPACE_CLOSED');
    if (base) {
      if (this.base && resolve(this.base) !== resolve(base)) throw Error('AUTHORING_WORKSPACE_CONFLICT');
      this.base = base;
    }
    if (!this.base) throw Error('AUTHORING_WORKSPACE_CLOSED');
    // No cancellation check here: the model adapter owns cancellation semantics; downloads check it below.
    const { id, owner_user_id, project_id, input_revision, input_hash } = ctx.run;
    const binding = JSON.stringify([ctx.lease.token, id, owner_user_id, project_id, input_revision, input_hash.trim()]);
    if (this.binding && this.binding !== binding) throw Error('INPUT_REVISION_CONFLICT');
    this.binding = binding;
    if (this.root) return this.root;
    await mkdir(this.base, { recursive: true, mode: 0o700 });
    const root = await mkdtemp(join(this.base, 'run-'));
    live.add(root);
    if (!exitHook) {
      exitHook = true;
      process.once('exit', () => { for (const dir of live) removeTreeSync(dir); });
    }
    for (const dir of ['shared/materials', 'shared/knowledge', 'shared/financial', 'host/staging', 'tasks'])
      await mkdir(join(root, dir), { recursive: true, mode: 0o700 });
    await writeFile(join(root, 'shared', READ_PROBE), 'shared\n', { mode: 0o400 });
    this.root = root;
    await this.seal();
    return root;
  }

  /** Directory under which the model adapter creates its per-attempt cwd/home. */
  async tasksDir(ctx: StageContext, base?: string) { return join(await this.open(ctx, base), 'tasks'); }

  /** shared/ is the only extra path granted to the sandbox, read-only. */
  readRoots(): string[] { return this.shared ? [this.shared] : []; }

  private async seal() {
    const shared = this.shared!;
    for (const dir of [...SHARED_LINKS, 'financial']) await chmod(join(shared, dir), 0o500);
    await chmod(shared, 0o500);
  }

  private async unsealed<T>(work: () => Promise<T>): Promise<T> {
    const run = this.writes.then(async () => {
      const shared = this.shared!;
      await chmod(shared, 0o700);
      for (const dir of [...SHARED_LINKS, 'financial']) await chmod(join(shared, dir), 0o700);
      try { return await work(); } finally { await this.seal(); }
    });
    this.writes = run.catch(() => undefined);
    return run;
  }

  private target(path: string) {
    const [top] = path.split('/');
    if (!/^[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)+$/.test(path) || path.split('/').some(p => p === '.' || p === '..')
      || !(SHARED_LINKS as readonly string[]).includes(top) && top !== 'financial') throw Error('INPUT_PATH_INVALID');
    const absolute = resolve(this.shared!, path);
    if (!absolute.startsWith(resolve(this.shared!) + sep)) throw Error('INPUT_PATH_INVALID');
    return absolute;
  }

  /** Already present with the same bytes? A different hash for the same name is a different input. */
  private present(path: string, sha256: string) {
    const known = this.files.get(path);
    if (known && known !== sha256) throw Error('INPUT_REVISION_CONFLICT');
    return known === sha256;
  }

  private async place(path: string, staged: string) {
    const target = this.target(path);
    await mkdir(dirname(target), { recursive: true, mode: 0o700 });
    await chmod(staged, 0o400);
    await rename(staged, target);
  }

  /** Download a private blob into shared/ once per run; later calls with the same path and hash are free. */
  async putBlob(ctx: StageContext, path: string, objectKey: string, sha256: string, max: number): Promise<boolean> {
    await this.open(ctx);
    this.target(path);
    if (this.present(path, sha256)) return false;
    return this.unsealed(async () => {
      if (this.present(path, sha256)) return false;                // another task placed it while we waited
      const staged = join(this.host!, 'staging', `${digest(Buffer.from(path)).slice(0, 16)}-${process.pid}`);
      try {
        ctx.signal.throwIfAborted();
        const received = await readBlobToFile(ctx.blobs, objectKey, staged, max);
        if (!received || received.sha256 !== sha256) throw Error('INPUT_REVISION_CONFLICT');
        await this.place(path, staged);
      } finally { await rm(staged, { force: true }); }
      this.files.set(path, sha256);
      return true;
    });
  }

  /** Small host-generated inputs (knowledge text) go through the same once-per-run rule. */
  async putBytes(ctx: StageContext, path: string, bytes: Buffer): Promise<boolean> {
    await this.open(ctx);
    this.target(path);
    const sha256 = digest(bytes);
    if (this.present(path, sha256)) return false;
    return this.unsealed(async () => {
      if (this.present(path, sha256)) return false;
      const staged = join(this.host!, 'staging', `${digest(Buffer.from(path)).slice(0, 16)}-${process.pid}`);
      try { await writeFile(staged, bytes, { mode: 0o600 }); await this.place(path, staged); }
      finally { await rm(staged, { force: true }); }
      this.files.set(path, sha256);
      return true;
    });
  }

  /**
   * Build the direct financial index once per run. `build` runs in the first task's cwd; its material index is
   * published read-only to shared/financial and its frozen plan is kept in host/. Later tasks receive the plan
   * (their own scratch copy) and search the shared index.
   */
  async financialOnce(build: () => Promise<{ plan: Buffer; index?: string }>): Promise<{ plan: Buffer; index?: string; built: boolean }> {
    let built = false;
    this.financial ??= (async () => {
      built = true;
      const result = await build();
      let index: string | undefined;
      if (result.index) {
        index = await this.unsealed(async () => {
          const staged = join(this.host!, 'staging', `material-index-${process.pid}`);
          const { copyFile } = await import('node:fs/promises');
          await copyFile(result.index!, staged);
          await this.place('financial/direct-material-index.jsonl', staged);
          return join(this.shared!, 'financial', 'direct-material-index.jsonl');
        });
      }
      await writeFile(join(this.host!, 'financial-plan.json'), result.plan, { mode: 0o600 });
      return { plan: result.plan, index };
    })();
    try { return { ...(await this.financial), built }; }
    catch (error) { this.financial = undefined; throw error; }
  }

  /** Link cwd/materials and cwd/knowledge to shared/ and declare the links for the path checks. */
  async attach(cwd: string): Promise<SharedLinkManifest> {
    const shared = this.shared;
    if (!shared) throw Error('AUTHORING_WORKSPACE_CLOSED');
    const links: Record<string, string> = {};
    for (const name of SHARED_LINKS) {
      const target = join(shared, name);
      // Windows has no unprivileged directory symlinks; a junction resolves the same way for every reader.
      await symlink(target, join(cwd, name), process.platform === 'win32' ? 'junction' : 'dir');
      links[name] = target;
    }
    const index = join(shared, 'financial', 'direct-material-index.jsonl');
    const manifest: SharedLinkManifest = { version: 'run-workspace-v1', links, read_roots: [shared],
      ...(await stat(index).then(() => ({ material_index: index }), () => ({}))) };
    await writeFile(join(cwd, WORKSPACE_MANIFEST), JSON.stringify(manifest), { mode: 0o400 });
    return manifest;
  }

  async dispose() {
    this.disposed = true;
    await this.writes;
    const root = this.root;
    this.root = undefined;
    if (!root) return;
    live.delete(root);
    removeTreeSync(root);
  }
}

/**
 * Worker start: remove run workspaces left by a killed process (SIGKILL, OOM, power loss). Only directories
 * older than `maxAgeMs` and not owned by this process are removed; a live worker on the same host keeps
 * its lease heartbeat well below that age.
 */
export async function sweepRunWorkspaces(base: string, maxAgeMs = 24 * 3600_000, now = Date.now()): Promise<string[]> {
  const removed: string[] = [];
  const names = await readdir(base).catch(() => [] as string[]);
  for (const name of names) {
    if (!/^run-[A-Za-z0-9]+$/.test(name)) continue;
    const path = join(base, name);
    if (live.has(path)) continue;
    const s = await lstat(path).catch(() => undefined);
    if (!s?.isDirectory() || now - s.mtimeMs < maxAgeMs) continue;
    removeTreeSync(path);
    removed.push(relative(base, path));
  }
  return removed;
}

/** Base directory of run workspaces for the file-authoring stage (sibling of the attempt directories). */
export function runWorkspaceBase(stagingRoot: string) { return join(stagingRoot, 'file-authoring-runs'); }
