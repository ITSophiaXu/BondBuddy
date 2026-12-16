import type {UnifiedAuthoringInput} from '@bondbuddy/contracts';
import {DIRECT_DOCX_RULE_LIST_VERSION} from './direct-docx-rules.js';

export type ProspectusEngine='whole'|'multi-chapter';

export function prospectusEngine(env:NodeJS.ProcessEnv=process.env):ProspectusEngine {
  const engine=env.BB_PROSPECTUS_ENGINE??'whole';
  if(engine!=='whole'&&engine!=='multi-chapter')
    throw Error('BB_PROSPECTUS_ENGINE must be whole or multi-chapter');
  return engine;
}

/** An old input_lock without an engine predates the switch and must stay whole. */
export function lockProspectusEngine(authoring:UnifiedAuthoringInput,jobType:string|undefined,
  saved:Record<string,unknown>|undefined,hash:string):ProspectusEngine|undefined {
  const eligible=jobType==='update_direct'&&!authoring.review_revision&&authoring.format_policy?.version==='direct-docx-v1'
    &&authoring.direct_rule_list_version===DIRECT_DOCX_RULE_LIST_VERSION&&authoring.word_delivery_policy==='revision_only_v1';
  if(saved&&Object.hasOwn(saved,'prospectus_engine')){
    const engine=saved.prospectus_engine;
    if(!eligible||saved.input_hash!==hash||(engine!=='whole'&&engine!=='multi-chapter'))
      throw Error('INPUT_REVISION_CONFLICT');
    return engine;
  }
  return eligible?(saved?'whole':prospectusEngine()):undefined;
}
