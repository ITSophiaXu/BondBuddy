import { join } from 'node:path';
import { digest } from '@bondbuddy/api/data';
import { readFormatFile, WORD_FILE_MAX, type FormatFileRef } from './file-authoring-format.js';
import type { StageContext } from './run-pipeline.js';

/** A durable candidate, not an accepted delivery. Keep the existing journal wire shape. */
export type AuthoringTaskResult<Version extends string = string> = {
  version: Version;
  input_hash: string;
  files: Record<string, FormatFileRef>;
  summary: Record<string, unknown>;
  error?: string;
};

export type AuthoringCandidate = {cwd:string; shared:string; lockedInput:Buffer; plan?:Buffer};
export type AuthoringOutput = {
  name: string;
  mediaType: string;
  required?: boolean;
  maxBytes?: number;
  /** Host-owned evidence overrides any model file of the same name. It may also name the
   * declared location of a model file outside output/; undefined counts as a missing output. */
  fromHost?: (candidate:AuthoringCandidate) => Buffer | undefined | Promise<Buffer | undefined>;
};

export function authoringPrefix(ctx:StageContext){
  return `owners/${ctx.run.owner_user_id}/projects/${ctx.run.project_id}/runs/${ctx.run.id}/file-authoring/`;
}

async function readCandidate(root:string,name:string,max:number){
  try { return await readFormatFile(root,name,max); }
  catch(error){
    // A missing or unsafe model file is not evidence. Preserve usage and diagnose missing outputs.
    if(error instanceof Error && (error.message==='WORD_OUTPUT_UNSAFE' || 'code' in error && error.code==='ENOENT'))return;
    throw error;
  }
}

export async function collectAuthoringOutputs(ctx:StageContext, candidate:AuthoringCandidate, outputs:readonly AuthoringOutput[],
  callId:string, response?:{text:string;diagnostics?:unknown}){
  const files:Record<string,FormatFileRef>={};
  const store=async(name:string,bytes:Buffer,mediaType:string,max:number)=>{
    ctx.signal.throwIfAborted();
    if(!bytes.length || bytes.length>max)throw Error('WORD_OUTPUT_UNSAFE');
    const sha256=digest(bytes),key=`${authoringPrefix(ctx)}${callId}/${sha256}/${name}`;
    await ctx.blobs.put(key,bytes,mediaType);
    const stored=await ctx.blobs.getIfExistsBounded(key,max);
    if(!stored||stored.length!==bytes.length||digest(stored)!==sha256)throw Error('AUTHORING_OUTPUT_STORE_FAILED');
    files[name]={key,sha256,byte_size:bytes.length};
  };
  for(const output of outputs){
    const {name,mediaType,maxBytes=WORD_FILE_MAX,fromHost}=output;
    const bytes=fromHost?await fromHost(candidate):await readCandidate(join(candidate.cwd,'output'),name,maxBytes);
    if(bytes)await store(name,bytes,mediaType,maxBytes);
  }
  const missing=outputs.filter(o=>o.required&&!files[o.name]).map(o=>o.name);
  if(missing.length){
    const worklog=(await readCandidate(join(candidate.cwd,'scratch'),'工作记录.md',256*1024))?.toString('utf8')??null;
    const metadata={version:'file-authoring-diagnostic-v1',input_hash:ctx.run.input_hash.trim(),
      call_id:callId,accepted:false,last_message:response?.text.slice(0,32768)??null};
    let diagnostic=Buffer.from(JSON.stringify({...metadata,command_tail:response?.diagnostics??null,worklog}));
    if(diagnostic.length>512*1024)diagnostic=Buffer.from(JSON.stringify({...metadata,details_omitted:'512KiB_limit'}));
    await store('diagnostic.json',diagnostic,'application/json',512*1024);
  }
  return {files,missing};
}
