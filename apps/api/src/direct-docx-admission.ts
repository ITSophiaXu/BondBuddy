import type { PoolClient } from 'pg';
import { isMarketOffering, sameFormatTemplate, type Market, type Offering, type SourceMaterialPin, type UnifiedAuthoringInput } from '@bondbuddy/contracts';

const DOCX='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const RULE_LIST_VERSION='direct-docx-rules-v2' as const;
const groupPattern=/^[a-z][a-z0-9-]{0,31}$/;

export type DirectDocxJobKind = 'update_direct'|'update_direct_bounded';
export function directDocxJobKind(authoring:{direct_authoring_version?:string}):DirectDocxJobKind {
  return authoring.direct_authoring_version==='bounded-v1'?'update_direct_bounded':'update_direct';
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

type BoundedRollout = {enabled:boolean; market:Market|null; offering:Offering|null;
  materials:readonly {material_id:string;role:string;media_type?:string}[]};

export function enableDirectDocx(authoring:UnifiedAuthoringInput, rollout?:BoundedRollout):void {
  const policy=authoring.format_policy;
  if(!policy||policy.version!=='source-format-v1'||policy.mode!=='preserve_docx'||(policy.selection!=='explicit'&&policy.selection!=='automatic')||policy.template?.kind!=='material')
    throw new Error('Direct DOCX requires a locked material');
  authoring.format_policy={version:'direct-docx-v1',mode:'preserve_docx',selection:policy.selection,template:policy.template};
  authoring.direct_rule_list_version=RULE_LIST_VERSION;
  if (!rollout?.enabled || rollout.market!=='sse' || rollout.offering!=='private' ||
      authoring.requirements.length!==0 || authoring.review_result || authoring.review_revision) return;
  const source=authoring.source_prospectuses.find(item=>sameFormatTemplate(item,policy.template));
  const updates=rollout.materials.filter(item=>item.material_id!==source?.material_id);
  const workbook='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  const financialRoles=new Set(['audit','financial','interimFinancial','notes','accountDetails','debt','outstandingBonds']);
  if(source?.relation==='same_issuer' && updates.some(item=>item.media_type===workbook) &&
      updates.every(item=>(item.media_type===workbook||item.media_type===DOCX) && financialRoles.has(item.role))) {
    authoring.direct_authoring_version='bounded-v1';
  }
}
