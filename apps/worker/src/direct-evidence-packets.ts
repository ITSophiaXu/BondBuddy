/** Each business judgment is bound to the exact host-indexed location and evidence. */
export type EvidenceGroup={id:string;kind:string;location:string;old:string;evidence:string[];allowed_actions:string[];
  facts:Record<string,unknown>[];knowledge:Record<string,unknown>[];[key:string]:unknown};
export type ResponseRow={id:string;action:string;text:string;evidence:string[]};
export type EvidenceResponse={decisions:ResponseRow[]};
export type ApprovedEdit={obligation_id:string;kind:string;location:string;old:string;new:string;evidence:string[];[key:string]:unknown};
export const MAX_PACKETS=8;
const MAX_PACKET_BYTES=180_000;

export function evidenceSchema(packet:EvidencePacket) {
  const ids=packet.groups.map(group=>group.id);
  const actions=[...new Set(packet.groups.flatMap(group=>group.allowed_actions))];
  return {type:'object',additionalProperties:false,required:['decisions'],properties:{
    decisions:{type:'array',minItems:ids.length,maxItems:ids.length,items:{
      type:'object',additionalProperties:false,required:['id','action','text','evidence'],properties:{
        id:{type:'string',enum:ids},action:{type:'string',enum:actions},
        text:{type:'string',minLength:1,maxLength:12000},evidence:{type:'array',minItems:1,items:{type:'string'}}}}}}};
}

/** Source text is sent once per packet even when hundreds of locations cite the same fact. */
function payload(groups:EvidenceGroup[]){
  const refs=new Map<string,string>();
  const sources:Record<string,Record<string,unknown>|string>={};
  const alias=(source:string)=>{
    if(!refs.has(source)){const id='s'+refs.size;refs.set(source,id);sources[id]=source;}
    return refs.get(source)!;
  };
  const items=groups.map(group=>{
    const {facts,knowledge,evidence,id,location,old,allowed_actions,kind,...context}=group;
    for(const entry of [...facts,...knowledge]){
      if(typeof entry.source==='string'){const {source,...fields}=entry;sources[alias(source)]={source,...fields};}
    }
    return {id,kind,old,location,allowed_actions,evidence:evidence.map(alias),context};
  });
  return {data:{sources,items},refs:new Map([...refs].map(([key,id])=>[id,key]))};
}

export function evidencePackets(groups:EvidenceGroup[],limit=MAX_PACKETS){
  if(new Set(groups.map(g=>g.id)).size!==groups.length)throw Error('INPUT_REVISION_CONFLICT');
  if(!groups.length)return [];
  const equivalents=new Map<string,EvidenceGroup[]>();
  const representatives:EvidenceGroup[]=[];
  for(const group of groups){
    const {id,location,...meaning}=group;
    // A reference to this exact historical location varies across copies. Other
    // evidence, context, prior text, scope and permitted actions must all agree.
    // Narrative or structural judgments stay tied to their own surrounding prose.
    const key=group.kind==='table_cell' || group.kind==='period_header'
      ? JSON.stringify({...meaning,evidence:meaning.evidence.map(ref=>ref.endsWith('#'+location)?ref.slice(0,-location.length)+'@self':ref)})
      : id;
    const siblings=equivalents.get(key);
    if(siblings)siblings.push(group);
    else {equivalents.set(key,[group]);representatives.push(group);}
  }
  const members=new Map([...equivalents.values()].map(set=>[set[0]!.id,set]));
  const buckets:EvidenceGroup[][]=[];
  // Keep similar decisions near one another and size by the actual compact wire input.
  const ordered=representatives.sort((a,b)=>a.kind.localeCompare(b.kind)||a.location.localeCompare(b.location)||a.id.localeCompare(b.id));
  let at=0;
  while(at<ordered.length && buckets.length<limit){
    let low=1,high=Math.min(96,ordered.length-at),best=0;
    while(low<=high){
      const count=Math.floor((low+high)/2);
      if(Buffer.byteLength(JSON.stringify(payload(ordered.slice(at,at+count)).data))<=MAX_PACKET_BYTES && count<=96){
        best=count;low=count+1;
      }else high=count-1;
    }
    if(!best)break;
    buckets.push(ordered.slice(at,at+best));at+=best;
  }
  if(at!==ordered.length)throw Error('DIRECT_PACKET_CAPACITY');
  return buckets.map(part=>({groups:part,members,...payload(part)}));
}
export type EvidencePacket=ReturnType<typeof evidencePackets>[number];

export function decodeDecisions(packet:EvidencePacket,value:unknown,onInvalid?:(reason:string)=>void):{operations:ApprovedEdit[];decisions:Record<string,unknown>[]} | null{
  const invalid=(reason:string)=>{onInvalid?.(reason);return null;};
  const rows=(value as EvidenceResponse|null)?.decisions;
  if(!Array.isArray(rows)||rows.length!==packet.groups.length)return invalid('decision_count');
  const groups=new Map(packet.groups.map(g=>[g.id,g]));
  const operations:ApprovedEdit[]=[],decisions:Record<string,unknown>[]=[];
  for(const row of rows){
    const group=groups.get(row?.id);
    if(!group)return invalid('unknown_or_duplicate_id');
    if(!group.allowed_actions.includes(row.action))return invalid('action');
    if(typeof row.text!=='string'||row.text.length>12000||!row.text.trim())return invalid('text');
    if(!Array.isArray(row.evidence)||!row.evidence.length)return invalid('evidence');
    groups.delete(row.id);
    const choice=({insert_after:'suggested_insert',replace:'suggested_replace',retain:'suggested_retain'} as Record<string,string>)[row.action];
    const suggested=choice && group[choice];
    const selected=typeof suggested==='string' && suggested.length>0 &&
      (row.text==='@'+choice || row.text===suggested);
    const approvedText=selected?suggested:row.text;
    if(row.text.startsWith('@suggested_')&&!selected)return invalid('suggestion');
    const refs=selected && row.evidence.length===1 && row.evidence[0]==='@bound'
      ? group.evidence : row.evidence.map(id=>packet.refs.get(id));
    if(!refs.every((r):r is string=>!!r&&group.evidence.includes(r)))return invalid('evidence');
    for(const member of packet.members.get(group.id)!){
      const evidence=[...new Set(refs.map(ref=>member.evidence[group.evidence.indexOf(ref)]!))];
      if(row.action==='retain'||row.action==='unresolved'){
        decisions.push({obligation_id:member.id,action:row.action,reason:approvedText,evidence});
        continue;
      }
      if(!['replace','insert_after','insert_row'].includes(row.action))return invalid('action');
      if(row.action==='insert_row' && (member.structure_verified!==true || !Array.isArray(member.cells) || row.text!==member.cells[0]))return invalid('structure');
      operations.push({obligation_id:member.id,kind:row.action,location:member.location,old:member.old,new:approvedText,evidence,
        ...(row.action==='insert_row'?{host_authorized:true,cells:member.cells}:{})});
    }
  }
  return {operations,decisions};
}
