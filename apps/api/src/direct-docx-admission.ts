import type { PoolClient } from 'pg';
import { isMarketOffering, sameFormatTemplate, supportsBoundedDirectInput, type BoundedDirectProject, type Market, type Offering, type SourceMaterialPin, type UnifiedAuthoringInput } from '@bondbuddy/contracts';
import { Problem } from './data.js';

const DOCX='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const RULE_LIST_VERSION='direct-docx-rules-v2' as const;
const groupPattern=/^[a-z][a-z0-9-]{0,31}$/;

export type DirectDocxJobKind = 'update_direct'|'update_direct_bounded';
export function directDocxJobKind(authoring:UnifiedAuthoringInput,project:BoundedDirectProject,userPrompt?:string):DirectDocxJobKind {
  if(authoring.direct_authoring_version!=='bounded-v1')return 'update_direct';
  if(userPrompt?.trim() || !supportsBoundedDirectInput(authoring,project))
    throw new Problem(422,'INPUT_REQUIRED','请先在项目材料页保存补充要求，重新确认输入版本后再开始更新。');
  return 'update_direct_bounded';
}

export async function directDocxWorkerAvailable(db:PoolClient,env:NodeJS.ProcessEnv,kind:DirectDocxJobKind='update_direct'):Promise<boolean> {
  const group=env.BB_DIRECT_DOCX_WORKER_GROUP;
  if(!group||!groupPattern.test(group))return false;
  const seconds=Number(env.BB_DIRECT_DOCX_HEARTBEAT_MAX_AGE_SECONDS??30);
  if(!Number.isSafeInteger(seconds)||seconds<5||seconds>300)return false;
  const q=await db.query(`SELECT 1 FROM bb_worker_heartbeats
    WHERE stopped_at IS NULL AND split_part(worker_id,'_',1)=$1
      AND last_seen_at>now()-make_interval(secs=>$2)
      AND 'run'=ANY(kinds) AND $3=ANY(run_kinds) LIMIT 1`,[group,seconds,kind]);
  return q.rowCount===1;
}

export function directDocxEligible(input:{kind:string;market:Market|null;offering:Offering|null;issuerName:string|null;
  authoring:UnifiedAuthoringInput;materials:readonly (SourceMaterialPin&{media_type?:string})[]}):boolean {
  const {authoring}=input,policy=authoring.format_policy;
  if(input.kind!=='update'||!input.market||!input.offering||!isMarketOffering(input.market,input.offering)||!input.issuerName ||
      authoring.previous_output || policy?.version!=='source-format-v1'||policy.mode!=='preserve_docx'||
      (policy.selection!=='explicit'&&policy.selection!=='automatic')||policy.template?.kind!=='material')return false;
  const source=authoring.source_prospectuses.find(item=>sameFormatTemplate(item,policy.template));
  const material=input.materials.find(item=>sameFormatTemplate(item,policy.template));
  return !!source && !!material && material.media_type===DOCX &&
    ['same_issuer','parent','subsidiary'].includes(source.relation ?? '');
}

type BoundedRollout = BoundedDirectProject & {enabled:boolean; materials:readonly (SourceMaterialPin & {media_type?:string})[]};

export function enableDirectDocx(authoring:UnifiedAuthoringInput, rollout?:BoundedRollout):void {
  const policy=authoring.format_policy;
  if(!policy||policy.version!=='source-format-v1'||policy.mode!=='preserve_docx'||(policy.selection!=='explicit'&&policy.selection!=='automatic')||policy.template?.kind!=='material')
    throw new Error('Direct DOCX requires a locked material');
  authoring.format_policy={version:'direct-docx-v1',mode:'preserve_docx',selection:policy.selection,template:policy.template};
  authoring.direct_rule_list_version=RULE_LIST_VERSION;
  if(rollout?.enabled && supportsBoundedDirectInput(authoring,rollout,rollout.materials)) {
    authoring.direct_authoring_version='bounded-v1';
  }
}
