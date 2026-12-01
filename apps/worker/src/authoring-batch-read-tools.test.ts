import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtemp,mkdir,writeFile,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {createBatchReadTools} from './authoring-batch-read-tools.js';

const inputHash='a'.repeat(64);
const records=[
 {file:'materials/m0.docx',location:'docx/p/0',text:'2023年末资产总额100万元'},
 {file:'materials/m0.docx',location:'docx/t/1/0/0',text:'项目'},
 {file:'materials/m0.docx',location:'docx/t/1/0/1',text:'2023年末'},
 {file:'materials/m0.docx',location:'docx/t/1/1/0',text:'资产总额'},
 {file:'materials/m0.docx',location:'docx/t/1/1/1',text:'123'.repeat(1600)},
];
const index=records.map(row=>JSON.stringify(row)).join('\n')+'\n';
const map={version:'direct-candidate-map-v1',input_hash:inputHash,baseline_path:'materials/m0.docx',
 index_sha256:createHash('sha256').update(index).digest('hex'),chapters:[{name:'第五节',candidates:[
  {id:'1'.repeat(16),kind:'period_table',location:'docx/t/1',preview:'2023年末',status:'pending_review'}]}]};

test('batch reader returns multiple exact locations and a truthful table cursor',()=>{
 const tools=createBatchReadTools(index,map,inputHash);
 const listed=tools.listCandidates({});assert.equal(listed.total,1);
 const first=tools.readBatch({selections:[{file:'materials/m0.docx',location:'docx/p/0'},
   {file:'materials/m0.docx',location:'docx/t/1'}],max_bytes:4096});
 assert.equal(first.results[0].complete,true);
 assert.equal(first.results[1].complete,false);
 assert.ok(first.results[1].next_offset!==null);
 const rest=tools.readBatch({selections:[{file:'materials/m0.docx',location:'docx/t/1',offset:first.results[1].next_offset!}],max_bytes:10000});
 assert.equal(rest.results[0].complete,true);
 assert.equal(rest.results[0].next_offset,null);
 assert.throws(()=>tools.readBatch({selections:[{file:'materials/m0.docx',location:'../input.json'}]}),/BATCH_ARGUMENT_INVALID/);
});

test('batch reader rejects a changed index rather than serving unbound text',()=>{
 assert.throws(()=>createBatchReadTools(index+'{}\n',map,inputHash),/BATCH_SOURCE_INVALID/);
});

test('candidate listing stays below the default tool output budget and keeps a cursor',()=>{
 const large={...map,chapters:[{name:'第五节',candidates:Array.from({length:30},(_,i)=>({
  id:i.toString(16).padStart(16,'0'),kind:'period_table',location:`docx/t/${i}`,preview:'期间及财务表'.repeat(30),status:'pending_review'}))}]};
 const listed=createBatchReadTools(index,large,inputHash).listCandidates({chapter:'第五节',limit:30});
 assert.ok('items' in listed);
 if(!('items' in listed))return;
 assert.ok(Buffer.byteLength(JSON.stringify(listed))<=8192);
 assert.ok(listed.items.length<30);
 assert.equal(listed.next_offset,listed.items.length);
});

test('multi-term source search pages beyond the old first three matches',()=>{
 const sourceRows=Array.from({length:12},(_,i)=>({file:'materials/m1.docx',location:`docx/p/${i}`,text:`2025年6月末 资产总额 第${i}处`}));
 const all=[...records,...sourceRows];
 const sourceIndex=all.map(row=>JSON.stringify(row)).join('\n')+'\n';
 const sourceMap={...map,index_sha256:createHash('sha256').update(sourceIndex).digest('hex')};
 const tools=createBatchReadTools(sourceIndex,sourceMap,inputHash);
 const first=tools.searchIndex({terms:['2025年6月末','资产总额'],scope:'sources',limit:5});
 assert.equal(first.counts['2025年6月末'],12);
 assert.equal(first.counts['资产总额'],12);
 assert.equal(first.items.length,5);
 assert.equal(first.next_offset,5);
 const next=tools.searchIndex({terms:['2025年6月末','资产总额'],scope:'sources',offset:5,limit:30});
 assert.equal(next.items.length,19);
 assert.equal(next.next_offset,null);
 assert.ok(next.items.every(item=>item.file==='materials/m1.docx'));
});

test('candidate progress survives a fresh MCP process as bounded model claims',async()=>{
 const root=await mkdtemp(join(tmpdir(),'bb-batch-read-'));
 try{
  await mkdir(join(root,'scratch'));
  await writeFile(join(root,'direct-material-index.jsonl'),index);
  await writeFile(join(root,'candidate-map.json'),JSON.stringify(map));
  await writeFile(join(root,'input.json'),JSON.stringify({input_hash:inputHash}));
  const script=fileURLToPath(new URL('./authoring-batch-read-tools.js',import.meta.url));
  const run=async(requests:object[])=>{
   const child=spawn(process.execPath,[script,root],{stdio:['pipe','pipe','pipe']});
   let output='',errors='';child.stdout.setEncoding('utf8');child.stderr.setEncoding('utf8');
   child.stdout.on('data',chunk=>output+=chunk);child.stderr.on('data',chunk=>errors+=chunk);
   child.stdin.end(requests.map(request=>JSON.stringify(request)).join('\n')+'\n');
   const code=await new Promise<number|null>(resolve=>child.on('close',resolve));
   assert.equal(code,0,errors);
   return output.trim().split('\n').map(line=>JSON.parse(line));
  };
  const changed=await run([{jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'update_candidates',arguments:{updates:[
   {id:'1'.repeat(16),status:'needs_verify',note:'synthetic review'}]}}}]);
  assert.equal(changed[0].result.content[0].text.includes('"saved":1'),true);
  const saved=JSON.parse(await readFile(join(root,'scratch','candidate-state.json'),'utf8'));
  assert.equal(saved.items['1'.repeat(16)].status,'needs_verify');
  const resumed=await run([{jsonrpc:'2.0',id:2,method:'tools/call',params:{name:'candidate_status',arguments:{}}}]);
  assert.match(resumed[0].result.content[0].text,/needs_verify/);
 }finally{await rm(root,{recursive:true,force:true});}
});
