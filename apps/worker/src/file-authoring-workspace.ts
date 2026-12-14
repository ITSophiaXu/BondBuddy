import { constants } from 'node:fs';
import { chmod, copyFile, mkdir, mkdtemp, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { digest, readBlobToFile } from '@bondbuddy/api/data';
import { readFormatFile, WORD_FILE_MAX } from './file-authoring-format.js';
import type { StageContext } from './run-pipeline.js';

/** One live pipeline lease, never a cache looked up by run ID or a checkpoint path. */
export class FileAuthoringWorkspace {
  private root?: string;
  private binding?: string;
  private inputDigest?: string;
  private active?: string;
  private readonly mounted = new Set<string>();
  private readonly inputs = new Map<string, string>();

  lockInput(bytes: Buffer) {
    const hash = digest(bytes);
    if (this.inputDigest && this.inputDigest !== hash) throw Error('INPUT_REVISION_CONFLICT');
    this.inputDigest = hash;
  }

  async openAttempt(base: string, ctx: StageContext) {
    ctx.signal.throwIfAborted();
    const { id, owner_user_id, project_id, input_revision, input_hash } = ctx.run;
    const binding = JSON.stringify([base, ctx.lease.token, id, owner_user_id, project_id, input_revision, input_hash.trim()]);
    if (this.binding && this.binding !== binding) throw Error('INPUT_REVISION_CONFLICT');
    if (this.active) throw Error('AUTHORING_WORKSPACE_BUSY');
    this.binding = binding;
    this.active = 'opening';
    await mkdir(base, { recursive: true, mode: 0o700 });
    if (await realpath(base) !== base) throw Error('WORD_OUTPUT_UNSAFE');
    const root = this.root ??= await mkdtemp(join(base, 'run-'));
    const cwd = await mkdtemp(join(root, 'task-'));
    this.active = cwd;
    return { cwd, dispose: async () => {
      if (this.active !== cwd) throw Error('AUTHORING_WORKSPACE_BUSY');
      try {
        // Python requires a real, single-link file beneath cwd. Transfer only
        // host-declared inputs between sequential attempts, never scratch/output.
        for (const path of this.mounted) {
          const source = join(cwd, path);
          if (await realpath(dirname(source)) !== dirname(source)) throw Error('WORD_OUTPUT_UNSAFE');
          await rename(source, join(root, path));
        }
      } finally {
        this.mounted.clear();
        await rm(cwd, { recursive: true, force: true });
        this.active = undefined;
      }
    } };
  }

  async prepareInputs(ctx: StageContext, cwd: string,
    materials: { path: string; sha256: string; objectKey: string }[],
    knowledge: { path: string; sha256: string; markdown: string }[]) {
    const root = this.root;
    if (root && this.active !== cwd) throw Error('AUTHORING_WORKSPACE_BUSY');
    const files = new Map<string, string>();
    const byHash = new Map<string, string>();
    for (const dir of ['materials', 'knowledge']) {
      await mkdir(join(cwd, dir), { mode: 0o700 });
      if (root) await mkdir(join(root, dir), { recursive: true, mode: 0o700 });
    }
    for (const file of [...materials, ...knowledge]) {
      ctx.signal.throwIfAborted();
      const { path, sha256 } = file;
      if (!/^(?:materials\/m\d+\.[a-z0-9]+|knowledge\/k\d+\.md)$/.test(path)) throw Error('WORD_OUTPUT_UNSAFE');
      if ('markdown' in file && digest(file.markdown) !== sha256) throw Error('INPUT_REVISION_CONFLICT');
      if (files.has(path)) throw Error('INPUT_REVISION_CONFLICT');
      const target = join(cwd, path);
      if (root && this.inputs.has(path)) {
        if (this.inputs.get(path) !== sha256 || digest(await readFormatFile(root, path)) !== sha256)
          throw Error('INPUT_REVISION_CONFLICT');
        await rename(join(root, path), target);
      } else {
        if ('objectKey' in file) {
          const previous = byHash.get(sha256);
          if (previous) {
            // Only pre-deduplication snapshots pin two distinct single-link names for the same bytes.
            await copyFile(previous, target, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
          } else {
            const received = await readBlobToFile(ctx.blobs, file.objectKey, target, WORD_FILE_MAX);
            if (!received || received.sha256 !== sha256 || !received.byteSize || received.byteSize > WORD_FILE_MAX)
              throw Error('INPUT_REVISION_CONFLICT');
          }
          await chmod(target, 0o400);
        } else await writeFile(target, file.markdown, { flag: 'wx', mode: 0o400 });
        if (root) this.inputs.set(path, sha256);
      }
      if (root) this.mounted.add(path);
      if ('objectKey' in file) byHash.set(sha256, target);
      files.set(path, sha256);
    }
    return files;
  }

  async dispose() {
    if (this.root) await rm(this.root, { recursive: true, force: true });
  }
}
