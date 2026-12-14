import { join } from 'node:path';
import { digest } from '@bondbuddy/api/data';
import { FORMAT_JSON_MAX, readFormatFile, WORD_FILE_MAX, type FormatFileRef } from './file-authoring-format.js';
import type { StageContext } from './run-pipeline.js';

export type AuthoringOutput = { name: string; required: boolean; source?: 'host' };
export type AuthoringFiles = { files: Record<string, FormatFileRef>; missing: string[] };

export function authoringPrefix(ctx: StageContext) {
  return `owners/${ctx.run.owner_user_id}/projects/${ctx.run.project_id}/runs/${ctx.run.id}/file-authoring/`;
}

export async function storeAuthoringFile(ctx: StageContext, callId: string, name: string, bytes: Buffer, limit = WORD_FILE_MAX) {
  const sha256 = digest(bytes), key = `${authoringPrefix(ctx)}${callId}/${sha256}/${name}`;
  const mediaType = name.endsWith('.docx') ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    : name.endsWith('.pdf') ? 'application/pdf' : name.endsWith('.json') ? 'application/json' : 'text/markdown';
  await ctx.blobs.put(key, bytes, mediaType);
  const stored = await ctx.blobs.getIfExistsBounded(key, limit);
  if (!stored || digest(stored) !== sha256) throw Error('AUTHORING_OUTPUT_STORE_FAILED');
  return { key, sha256, byte_size: bytes.length };
}

/** A missing host input must never fall back to a model-authored file of the same name. */
export async function collectAuthoringFiles(ctx: StageContext, cwd: string, callId: string,
  outputs: readonly AuthoringOutput[], hostFiles: ReadonlyMap<string, Buffer | string>): Promise<AuthoringFiles> {
  const files: Record<string, FormatFileRef> = {}, missing: string[] = [];
  for (const { name, required, source } of outputs) {
    if (!/^[a-zA-Z0-9_-]+\.(docx|pdf|json|md)$/.test(name)) throw Error('WORD_OUTPUT_UNSAFE');
    let bytes: Buffer | undefined;
    try {
      if (source === 'host') {
        const file = hostFiles.get(name);
        bytes = typeof file === 'string' ? await readFormatFile(cwd, file, name.endsWith('.json') ? FORMAT_JSON_MAX : WORD_FILE_MAX) : file;
      } else {
        const limit = name.endsWith('.md') ? 256 * 1024 : name.endsWith('.json') ? FORMAT_JSON_MAX : WORD_FILE_MAX;
        bytes = await readFormatFile(join(cwd, 'output'), name, limit);
      }
    } catch (error) {
      // Retain partial work and report absent/unsafe outputs through the durable result.
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT' && !(error instanceof Error && error.message === 'WORD_OUTPUT_UNSAFE')) throw error;
    }
    if (bytes) files[name] = await storeAuthoringFile(ctx, callId, name, bytes);
    else if (required) missing.push(name);
  }
  return { files, missing };
}
