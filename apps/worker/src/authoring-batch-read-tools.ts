/** Bounded, run-local candidate listing and multi-location source reading. */
import { createHash,randomUUID } from 'node:crypto';
import { readFile,writeFile,rename,lstat,rm } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';

const MAX_INDEX_BYTES = 64 * 1024 * 1024;
const MAX_RESULT_BYTES = 60 * 1024;
const MAX_LIST_BYTES = 7 * 1024;
type RecordRow = { file:string; location:string; text:string; note?:string };
type Candidate = { id:string; kind:string; location:string; mentions?:string[]; preview:string; status:string };
type CandidateMap = {version:string;input_hash:string;baseline_path:string;index_sha256:string;chapters:{name:string;candidates:Candidate[]}[]};
const schema=(properties:Record<string,unknown>,required:string[]=[])=>({type:'object',properties,required,additionalProperties:false});
export const batchReadToolDefinitions = [
  {name:'list_candidates',description:'Without chapter, summarize candidate counts by chapter. With chapter, list bounded unverified locations. Candidates are not approved facts or edits. Use read_batch to inspect originals and supporting material.',
    inputSchema:schema({chapter:{type:'string',maxLength:100},offset:{type:'integer',minimum:0},limit:{type:'integer',minimum:1,maximum:30}}),
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}},
  {name:'search_index',description:'Find every indexed location matching 1–12 literal terms across baseline, sources, or all files. Results are paged location hints with short previews; use read_batch for original text and follow next_offset until the relevant results are covered.',
    inputSchema:schema({terms:{type:'array',minItems:1,maxItems:12,items:{type:'string',minLength:2,maxLength:120}},scope:{type:'string',enum:['all','sources','baseline']},offset:{type:'integer',minimum:0},limit:{type:'integer',minimum:1,maximum:50}},['terms']),
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}},
  {name:'read_batch',description:'Read 1–8 exact indexed locations together. A DOCX table location docx/t/N returns all cells that fit. Every selection reports complete or next_offset; never infer that an incomplete table was read in full.',
    inputSchema:schema({selections:{type:'array',minItems:1,maxItems:8,items:schema({file:{type:'string',maxLength:120},location:{type:'string',maxLength:240},offset:{type:'integer',minimum:0}},['file','location'])},max_bytes:{type:'integer',minimum:4096,maximum:MAX_RESULT_BYTES}},['selections']),
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}},
  {name:'candidate_status',description:'Read bounded model-claimed progress by candidate ID after context reset. This does not verify facts, edits, or quality.',
    inputSchema:schema({offset:{type:'integer',minimum:0},limit:{type:'integer',minimum:1,maximum:30}}),
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}},
  {name:'update_candidates',description:'Save up to 50 model-claimed candidate statuses in one batch. Claims remain unverified and never authorize Word delivery.',
    inputSchema:schema({updates:{type:'array',minItems:1,maxItems:50,items:schema({id:{type:'string',pattern:'^[a-f0-9]{16}$'},status:{type:'string',enum:['pending_review','read','needs_judgment','edited','needs_verify','claimed_verified','blocked']},note:{type:'string',maxLength:256}},['id','status'])}},['updates']),
    annotations:{readOnlyHint:false,destructiveHint:false,idempotentHint:false,openWorldHint:false}},
];

function safeLocation(value:string):boolean{return /^[A-Za-z0-9._%\/-]{1,240}$/.test(value)&&!value.includes('..')&&!value.startsWith('/');}
function boundedPage<T,E extends Record<string,unknown>>(items:T[],offset:number,limit:number,extra:E){
  const page:T[]=[];
  for(const item of items.slice(offset,offset+limit)){
    const trial={...extra,total:items.length,items:[...page,item],next_offset:offset+page.length+1<items.length?offset+page.length+1:null};
    if(Buffer.byteLength(JSON.stringify(trial))>MAX_LIST_BYTES)break;
    page.push(item);
  }
  if(!page.length&&offset<items.length)throw Error('BATCH_OUTPUT_LIMIT');
  return {...extra,total:items.length,items:page,next_offset:offset+page.length<items.length?offset+page.length:null};
}
export function createBatchReadTools(indexText:string,map:CandidateMap,inputHash:string){
  if(Buffer.byteLength(indexText)>MAX_INDEX_BYTES||map.version!=='direct-candidate-map-v1'||map.input_hash!==inputHash||
    createHash('sha256').update(indexText).digest('hex')!==map.index_sha256)throw Error('BATCH_SOURCE_INVALID');
  const rows=indexText.trimEnd().split('\n').map(line=>JSON.parse(line) as RecordRow);
  const files=new Set(rows.map(row=>row.file));
  const chapters=map.chapters;
  return {
    listCandidates(args:{chapter?:string;offset?:number;limit?:number}){
      if(Object.keys(args).some(key=>!['chapter','offset','limit'].includes(key)))throw Error('BATCH_ARGUMENT_INVALID');
      if(!args.chapter)return {total:chapters.reduce((n,c)=>n+c.candidates.length,0),
        chapters:chapters.map(c=>({name:c.name,count:c.candidates.length,kinds:Object.fromEntries(
          [...new Set(c.candidates.map(item=>item.kind))].map(kind=>[kind,c.candidates.filter(item=>item.kind===kind).length]))})),
        claims:'Candidates only; inspect source and verify facts before editing.'};
      const selected=args.chapter?chapters.filter(c=>c.name===args.chapter):chapters;
      const items=selected.flatMap(c=>c.candidates.map(item=>({chapter:c.name,...item})));
      const offset=args.offset??0,limit=args.limit??20;
      if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>30)throw Error('BATCH_ARGUMENT_INVALID');
      return boundedPage(items,offset,limit,{claims:'Candidates only; inspect source and verify facts before editing.'});
    },
    searchIndex(args:{terms:string[];scope?:'all'|'sources'|'baseline';offset?:number;limit?:number}){
      if(Object.keys(args).some(key=>!['terms','scope','offset','limit'].includes(key))||!Array.isArray(args.terms)||
        args.terms.length<1||args.terms.length>12||args.terms.some(term=>typeof term!=='string'||term.length<2||term.length>120)||
        new Set(args.terms).size!==args.terms.length||!['all','sources','baseline'].includes(args.scope??'all'))throw Error('BATCH_ARGUMENT_INVALID');
      const offset=args.offset??0,limit=args.limit??30;
      if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>50)throw Error('BATCH_ARGUMENT_INVALID');
      const terms=args.terms.map(term=>({literal:term,lower:term.toLocaleLowerCase()}));
      const hits:{term:string;file:string;location:string;preview:string}[]=[];
      const counts=Object.fromEntries(terms.map(term=>[term.literal,0]));
      for(const row of rows){
        if(args.scope==='sources'&&row.file===map.baseline_path||args.scope==='baseline'&&row.file!==map.baseline_path)continue;
        const lower=row.text.toLocaleLowerCase();
        for(const term of terms){
          const at=lower.indexOf(term.lower);
          if(at<0)continue;
          counts[term.literal]++;
          const start=Math.max(0,at-50);
          hits.push({term:term.literal,file:row.file,location:row.location,preview:row.text.slice(start,Math.min(row.text.length,at+term.literal.length+100))});
        }
      }
      return boundedPage(hits,offset,limit,{counts,claims:'Location hints only; read original records before editing.'});
    },
    readBatch(args:{selections:{file:string;location:string;offset?:number}[];max_bytes?:number}){
      if(Object.keys(args).some(key=>!['selections','max_bytes'].includes(key))||!Array.isArray(args.selections)||args.selections.length<1||args.selections.length>8)throw Error('BATCH_ARGUMENT_INVALID');
      const budget=args.max_bytes??MAX_RESULT_BYTES;
      if(!Number.isSafeInteger(budget)||budget<4096||budget>MAX_RESULT_BYTES)throw Error('BATCH_ARGUMENT_INVALID');
      const result:{file:string;location:string;records:RecordRow[];next_offset:number|null;complete:boolean;error?:string}[]=[];
      let used=Buffer.byteLength(JSON.stringify({selections:args.selections,results:[],index_sha256:map.index_sha256}));
      for(const selection of args.selections){
        if(!selection||typeof selection.file!=='string'||!files.has(selection.file)||typeof selection.location!=='string'||!safeLocation(selection.location)||
          selection.offset!==undefined&&(!Number.isSafeInteger(selection.offset)||selection.offset<0))throw Error('BATCH_ARGUMENT_INVALID');
        const table=/^docx\/t\/\d+$/.test(selection.location);
        const matching=rows.filter(row=>row.file===selection.file&&(table?row.location.startsWith(selection.location+'/'):row.location===selection.location));
        if(!matching.length)throw Error('BATCH_LOCATION_MISSING');
        const offset=selection.offset??0;
        if(offset>matching.length)throw Error('BATCH_ARGUMENT_INVALID');
        const entry={file:selection.file,location:selection.location,records:[] as RecordRow[],next_offset:null as number|null,complete:true,error:undefined as string|undefined};
        used+=Buffer.byteLength(JSON.stringify({file:entry.file,location:entry.location,next_offset:0,complete:false,records:[]}));
        let next=offset;
        while(next<matching.length){
          const row=matching[next];const size=Buffer.byteLength(JSON.stringify(row));
          if(used+size>budget){if(next===offset)entry.error='record_exceeds_remaining_budget';break;}
          entry.records.push(row);used+=size;next++;
        }
        if(next<matching.length){entry.complete=false;entry.next_offset=next;}
        result.push(entry);
      }
      const response={index_sha256:map.index_sha256,results:result};
      if(Buffer.byteLength(JSON.stringify(response))>budget)throw Error('BATCH_OUTPUT_LIMIT');
      return response;
    },
  };
}

export async function serveBatchReadTools(root:string){
  const [indexText,mapText,inputText]=await Promise.all([
    readFile(join(root,'direct-material-index.jsonl'),'utf8'),readFile(join(root,'candidate-map.json'),'utf8'),readFile(join(root,'input.json'),'utf8')]);
  const map=JSON.parse(mapText) as CandidateMap,input=JSON.parse(inputText) as {input_hash:string};
  const tools=createBatchReadTools(indexText,map,input.input_hash);
  const candidateIds=new Set(map.chapters.flatMap(chapter=>chapter.candidates.map(item=>item.id)));
  const statePath=join(root,'scratch','candidate-state.json');
  type State={version:string;input_hash:string;index_sha256:string;items:Record<string,{status:string;note?:string}>};
  const readState=async():Promise<State>=>{
    let raw:string;
    try {const stat=await lstat(statePath);if(!stat.isFile()||stat.isSymbolicLink()||stat.size>1024*1024)throw Error('BATCH_STATE_INVALID');raw=await readFile(statePath,'utf8');}
    catch(error){if((error as NodeJS.ErrnoException).code==='ENOENT')return {version:'direct-candidate-state-v1',input_hash:input.input_hash,index_sha256:map.index_sha256,items:{}};throw error;}
    const state=JSON.parse(raw) as State;
    if(state.version!=='direct-candidate-state-v1'||state.input_hash!==input.input_hash||state.index_sha256!==map.index_sha256||
      !state.items||Array.isArray(state.items)||Object.keys(state.items).some(id=>!candidateIds.has(id)))throw Error('BATCH_STATE_INVALID');
    return state;
  };
  for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
    if(Buffer.byteLength(line)>16*1024)continue;
    let request:any;try{request=JSON.parse(line)}catch{continue}
    if(request?.id===undefined)continue;
    let result:unknown;
    try{
      if(request.method==='initialize')result={protocolVersion:request.params?.protocolVersion??'2024-11-05',capabilities:{tools:{}},serverInfo:{name:'bb-batch-read',version:'1.0.0'}};
      else if(request.method==='ping')result={};
      else if(request.method==='tools/list')result={tools:batchReadToolDefinitions};
      else if(request.method==='tools/call'){
        const args=request.params?.arguments??{};
        if(request.params?.name==='list_candidates'){
          const listed=tools.listCandidates(args),state=await readState();
          let output:unknown=listed;
          if('items' in listed){
            const page=boundedPage(listed.items.map(item=>({...item,claimed_state:state.items[item.id]??null})),0,listed.items.length,
              {claims:'Candidates only; inspect source and verify facts before editing.'});
            output={...page,total:listed.total,
              next_offset:page.next_offset!==null||listed.next_offset!==null?(args.offset??0)+page.items.length:null};
          }
          result={content:[{type:'text',text:JSON.stringify(output)}]};
        }
        else if(request.params?.name==='search_index')result={content:[{type:'text',text:JSON.stringify(tools.searchIndex(args))}]};
        else if(request.params?.name==='read_batch')result={content:[{type:'text',text:JSON.stringify(tools.readBatch(args))}]};
        else if(request.params?.name==='candidate_status'){
          if(Object.keys(args).some(key=>!['offset','limit'].includes(key)))throw Error('BATCH_ARGUMENT_INVALID');
          const offset=args.offset??0,limit=args.limit??20;
          if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>30)throw Error('BATCH_ARGUMENT_INVALID');
          const state=await readState(),items=Object.entries(state.items).map(([id,value])=>({id,...value}));
          result={content:[{type:'text',text:JSON.stringify(boundedPage(items,offset,limit,{input_hash:state.input_hash,claims:'Model progress only; independently verify edits and facts.'}))}]};
        }
        else if(request.params?.name==='update_candidates'){
          const updates=args.updates;
          if(Object.keys(args).some(key=>key!=='updates')||!Array.isArray(updates)||updates.length<1||updates.length>50)throw Error('BATCH_ARGUMENT_INVALID');
          const state=await readState(),seen=new Set<string>();
          for(const update of updates){
            if(!update||Object.keys(update).some(key=>!['id','status','note'].includes(key))||!candidateIds.has(update.id)||seen.has(update.id)||
              !['pending_review','read','needs_judgment','edited','needs_verify','claimed_verified','blocked'].includes(update.status)||
              update.note!==undefined&&(typeof update.note!=='string'||Buffer.byteLength(update.note)>256))throw Error('BATCH_ARGUMENT_INVALID');
            seen.add(update.id);state.items[update.id]={status:update.status,...(update.note?{note:update.note}:{})};
          }
          const body=JSON.stringify(state);if(Buffer.byteLength(body)>1024*1024)throw Error('BATCH_STATE_INVALID');
          const temporary=statePath+'.'+randomUUID()+'.tmp';
          try{await writeFile(temporary,body,{mode:0o600,flag:'wx'});await rename(temporary,statePath);}
          finally{await rm(temporary,{force:true});}
          result={content:[{type:'text',text:JSON.stringify({saved:updates.length,total:Object.keys(state.items).length,claims:'Model progress only; no fact or delivery verification.'})}]};
        }
        else throw Error('BATCH_ARGUMENT_INVALID');
      }else throw Error('BATCH_ARGUMENT_INVALID');
    }catch(error){result={isError:true,content:[{type:'text',text:error instanceof Error&&/^BATCH_[A-Z_]+$/.test(error.message)?error.message:'BATCH_UNAVAILABLE'}]};}
    process.stdout.write(JSON.stringify({jsonrpc:'2.0',id:request.id,result})+'\n');
  }
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)await serveBatchReadTools(process.argv[2]);
