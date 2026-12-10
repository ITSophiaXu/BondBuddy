import assert from 'node:assert/strict';
import test from 'node:test';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,mkdir,readFile,writeFile,rm,readdir,chmod,symlink,link,stat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve,delimiter} from 'node:path';
import {fileURLToPath} from 'node:url';
import {digest} from '@bondbuddy/api/data';
import {emptyUpdateDetails} from '@bondbuddy/contracts';
import {fileAuthoringStage} from './file-authoring-stage.js';
import {copyDirectAuthoringHelpers} from './direct-authoring-helpers.js';
import {prepareDirectFinancialWorkspace} from './direct-financial-workspace.js';
import {DIRECT_DOCX_RULE_LIST_VERSION} from './direct-docx-rules.js';
import type {UnifiedInput} from './unified-input.js';
import type {StageContext} from './run-pipeline.js';

const python=process.env.BONDBUDDY_TEST_PYTHON??process.env.BONDBUDDY_WORD_PYTHON;
const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
const env={...process.env,PYTHONIOENCODING:'utf-8',PYTHONPATH:[join(repo,'python'),join(repo,'python/tests')].join(delimiter)};
const execute=promisify(execFile);
const generate=String.raw`
import json,sys
from pathlib import Path
from financial_checker.fixtures import generate
folder=Path(sys.argv[1]);f=generate(seed=int(sys.argv[2]),transform=sys.argv[3],case=sys.argv[4]);f.save(folder)
print(json.dumps(f.data,ensure_ascii=False))
`;
async function fixture(root:string,transform:string,kind:string,seed:number){
  const generated=join(root,'fixture');
  const result=await execute(python!,['-c',generate,generated,String(seed),transform,kind],{env});
  const data=JSON.parse(result.stdout),source=await readFile(join(generated,'original.docx')),audit=await readFile(join(generated,'notes.docx'));
  const pins=[{material_id:'source',material_version:1,sha256:digest(source),role:'historical'},
    {material_id:'audit',material_version:1,sha256:digest(audit),role:'audit'}];
  const objects=new Map([['source',source],['audit',audit]]);
  const input:UnifiedInput={requirements:[],materials:pins.map(pin=>({pin,filename:pin.material_id+'.docx',mediaType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',objectKey:pin.material_id,records:[]})),
    manifest:{issuer_name:data.target.issuer_name,market:'sse',offering:'private',materials:pins,
      update_details:{...emptyUpdateDetails(),...data.target.details,authoring_mode:'unified_v1'},
      authoring:{version:'unified_v1',requirements:[],source_prospectuses:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval',
        direct_rule_list_version:DIRECT_DOCX_RULE_LIST_VERSION,
        format_policy:{version:'direct-docx-v1',mode:'preserve_docx',selection:'explicit',template:{kind:'material',...pins[0]!}}}}};
  const ctx={run:{id:'synthetic-run',owner_user_id:'owner',project_id:'project',input_hash:'a'.repeat(64)},lease:{checkpoint:{}},signal:new AbortController().signal,
    values:new Map(),blobs:{getIfExistsBounded:async(key:string)=>objects.get(key)??null}} as unknown as StageContext;
  return {input,ctx};
}
async function packageFiles(root:string,prefix=''):Promise<string[]>{
  const files:string[]=[];
  for(const entry of await readdir(root,{withFileTypes:true})){
    const path=prefix+entry.name;
    if(entry.isDirectory()&&entry.name!=='__pycache__')files.push(...await packageFiles(join(root,entry.name),path+'/'));
    else if(entry.isFile()&&/\.(py|json)$/.test(entry.name))files.push(path);
  }
  return files.sort();
}
// All documents below come from PR0's independent generator. The matrix was
// committed before changing production: the failure class is the actual
// workspace's omitted Python dependency, rather than a numeric parser rule.
for(const kind of ['update','correct','missing','ambiguous'])test(`real fresh workspace inventories PR0 ${kind} with the same frozen plan as the package entry`,{skip:!python,timeout:180000},async()=>{
  const transforms=kind==='update'?['identity','rename','members','scale','perturb','annual','quarter','half','unit','precision','rows','columns','tables','sections','continued','omitted_header','alias','width','ordinal']:['identity'];
  for(const [index,transform] of transforms.entries()){
    const root=await mkdtemp(join(tmpdir(),'bb-financial-start-'));
    try{
      const {input,ctx}=await fixture(root,transform,kind,8117+index),cwd=join(root,'task');await mkdir(cwd);let calls=0;
      const stage=fileAuthoringStage({load:async()=>input,model:options=>({name:'model_generation',run:async()=>{
        await options.fileWorkspace!.prepare(cwd);calls++;
        const first=JSON.parse(await readFile(join(cwd,'scratch/.host-financial-occurrences.json'),'utf8'));
        assert.ok(first.positions.length>0,`${kind}/${transform}: a valid financial original must not become an empty fallback`);
        assert.ok(!first.unresolved.includes('financial_inventory_unavailable'));
        await execute(python!,['-c','from pathlib import Path;from bondbuddy_file_authoring.direct_batch import index;import sys;index(Path(sys.argv[1]))',cwd],{cwd,env});
        assert.deepEqual(JSON.parse(await readFile(join(cwd,'scratch/.host-financial-occurrences.json'),'utf8')),first,'Standalone task and installed package must freeze identical requirements');
        const isolated={...process.env,PYTHONIOENCODING:'utf-8',PYTHONPATH:''};
        await execute(python!,[join(cwd,'direct_batch.py'),'index','--root',cwd],{cwd,env:isolated});
        assert.deepEqual(JSON.parse(await readFile(join(cwd,'scratch/.host-financial-occurrences.json'),'utf8')),first,'Task must start with no repository Python path');
        const source=join(repo,'python/bondbuddy_file_authoring');
        for(const name of await packageFiles(source))assert.deepEqual(await readFile(join(cwd,'bondbuddy_file_authoring',name)),await readFile(join(source,name)),`Unlisted/future dependencies must be bundled: ${name}`);
        // Module imports used by model scripts must preserve real package ancestry.
        await execute(python!,['-c','from word_patch import Patcher;from financial_occurrences import repair_document;from bondbuddy_file_authoring.financial.repeated_occurrences import *'],{cwd,env:isolated});
        return {kind:'done',value:{synthetic:true}};
      }})});
      assert.equal((await stage.run(ctx)).kind,'done');assert.equal(calls,1);
    }finally{await rm(root,{recursive:true,force:true});}
  }
});

test('index process failure is an infrastructure error, never a successful zero-position plan',{skip:!python},async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-financial-fault-'));
  try{
    await mkdir(join(root,'scratch'));await writeFile(join(root,'input.json'),JSON.stringify({input_hash:'a',baseline_sha256:'b'}));
    await writeFile(join(root,'direct_batch.py'),'raise RuntimeError("synthetic dependency unavailable")\n');
    await assert.rejects(prepareDirectFinancialWorkspace(root,python!));
    await assert.rejects(readFile(join(root,'scratch/.host-financial-occurrences.json')), {code:'ENOENT'});
  }finally{await rm(root,{recursive:true,force:true});}
});

test('success exit without a valid matching inventory cannot authorize generation',{skip:!python},async()=>{
  for(const plan of [null,{version:'financial-occurrences-v2',input_hash:'a',baseline_sha256:'b',positions:[],tables:[],source_facts:[],unresolved:['financial_inventory_unavailable']},
    {version:'financial-occurrences-v2',input_hash:'wrong',baseline_sha256:'b',positions:[],tables:[],source_facts:[],unresolved:[]},
    {version:'financial-occurrences-v2',input_hash:'a',baseline_sha256:'b',positions:null,tables:[],source_facts:[],unresolved:[]}]){
    const root=await mkdtemp(join(tmpdir(),'bb-financial-invalid-'));
    try{
      await mkdir(join(root,'scratch'));await writeFile(join(root,'input.json'),JSON.stringify({input_hash:'a',baseline_sha256:'b'}));
      await writeFile(join(root,'direct_batch.py'),'# synthetic successful exit without valid host inventory\n');
      if(plan)await writeFile(join(root,'scratch/.host-financial-occurrences.json'),JSON.stringify(plan));
      await assert.rejects(prepareDirectFinancialWorkspace(root,python!));
    }finally{await rm(root,{recursive:true,force:true});}
  }
});

test('a valid explicitly empty nonfinancial inventory remains permitted',{skip:!python},async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-financial-empty-'));
  try{
    await mkdir(join(root,'scratch'));await writeFile(join(root,'input.json'),JSON.stringify({input_hash:'a',baseline_sha256:'b'}));
    const plan={version:'financial-occurrences-v2',input_hash:'a',baseline_sha256:'b',positions:[],tables:[],source_facts:[],unresolved:[]};
    await writeFile(join(root,'direct_batch.py'),`import json\nfrom pathlib import Path\nPath('scratch/.host-financial-occurrences.json').write_text(${JSON.stringify(JSON.stringify(plan))},encoding='utf-8')\n`);
    await prepareDirectFinancialWorkspace(root,python!);
    assert.deepEqual(JSON.parse(await readFile(join(root,'scratch/.host-financial-occurrences.json'),'utf8')),plan);
  }finally{await rm(root,{recursive:true,force:true});}
});
test('new nested and sibling runtime modules and versioned data are discovered without a copy allowlist',{skip:!python},async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-python-bundle-'));
  try{
    const source=join(root,'source'),cwd=join(root,'task');await mkdir(cwd);
    const files:Record<string,string>={
      'bondbuddy_file_authoring/__init__.py':'',
      'bondbuddy_file_authoring/new_area/__init__.py':'',
      'bondbuddy_file_authoring/new_area/future.py':'value="future-runtime"\n',
      'bondbuddy_file_authoring/rules.json':'{"version":"synthetic-runtime"}',
      'bondbuddy_file_authoring/direct_batch.py':'from .new_area.future import value\nfrom bondbuddy_runtime_dependency import suffix\nprint(value+suffix)\n',
      'bondbuddy_runtime_dependency/__init__.py':'suffix="-dependency"\n',
      'tests/never_copy.py':'raise AssertionError("tests must stay outside task runtime")\n',
      'private.txt':'not executable runtime data'};
    for(const [name,value] of Object.entries(files)){await mkdir(resolve(source,name,'..'),{recursive:true});await writeFile(join(source,name),value);}
    const originals=new Map<string,string>();await copyDirectAuthoringHelpers(source,cwd,originals);
    const result=await execute(python!,[join(cwd,'direct_batch.py')],{cwd,env:{...process.env,PYTHONPATH:''}});
    assert.equal(result.stdout.trim(),'future-runtime-dependency');
    for(const [name,value] of Object.entries(files).filter(([name])=>name.startsWith('bondbuddy_'))){
      assert.equal(await readFile(join(cwd,name),'utf8'),value);assert.equal(originals.get(name),digest(value));
      if(process.platform!=='win32')assert.equal((await stat(join(cwd,name))).mode&0o222,0);
    }
    await assert.rejects(readFile(join(cwd,'tests/never_copy.py')),{code:'ENOENT'});
    await assert.rejects(readFile(join(cwd,'private.txt')),{code:'ENOENT'});
    assert.equal(originals.get('direct_batch.py'),digest(await readFile(join(cwd,'direct_batch.py'))));
  }finally{await rm(root,{recursive:true,force:true});}
});

test('linked runtime sources or preexisting task package paths cannot be copied or overwritten',async()=>{
  for(const kind of ['package-link','module-link','hard-link','destination-link']){
    const root=await mkdtemp(join(tmpdir(),'bb-python-unsafe-'));
    try{
      const source=join(root,'source'),cwd=join(root,'task'),outside=join(root,'outside');
      await mkdir(source);await mkdir(cwd);await mkdir(outside);await writeFile(join(outside,'original.py'),'synthetic outside bytes');
      const pkg=join(source,'bondbuddy_file_authoring');
      if(kind==='package-link')await symlink(outside,pkg,'junction');
      else{
        await mkdir(pkg);await writeFile(join(pkg,'__init__.py'),'');
        if(kind==='module-link')await symlink(join(outside,'original.py'),join(pkg,'module.py'));
        if(kind==='hard-link')await link(join(outside,'original.py'),join(pkg,'module.py'));
        if(kind==='destination-link')await symlink(outside,join(cwd,'bondbuddy_file_authoring'),'junction');
      }
      await assert.rejects(copyDirectAuthoringHelpers(source,cwd,new Map()));
      assert.equal(await readFile(join(outside,'original.py'),'utf8'),'synthetic outside bytes');
    }finally{await rm(root,{recursive:true,force:true});}
  }
});

test('trusted helper changes are caught at actual collection before model artifacts are retained',{skip:!python},async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-python-protected-'));
  try{
    const {input,ctx}=await fixture(root,'identity','correct',8117),cwd=join(root,'task');await mkdir(cwd);
    const stage=fileAuthoringStage({load:async()=>input,model:options=>({name:'model_generation',run:async()=>{
      await options.fileWorkspace!.prepare(cwd);
      const helper=join(cwd,'bondbuddy_file_authoring/financial/note_context.py');
      await chmod(helper,0o600);await writeFile(helper,'# synthetic unauthorized helper change\n');
      await assert.rejects(options.fileWorkspace!.collect(cwd,{call_id:'synthetic-call'} as Parameters<NonNullable<typeof options.fileWorkspace>['collect']>[1]),/INPUT_REVISION_CONFLICT/);
      return {kind:'done',value:{synthetic:true}};
    }})});
    assert.equal((await stage.run(ctx)).kind,'done');
  }finally{await rm(root,{recursive:true,force:true});}
});
test('a damaged PR0 source stops actual workspace preparation before any supplier call',{skip:!python},async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-financial-refusal-'));
  try{
    const {input,ctx}=await fixture(root,'identity','correct',8117),cwd=join(root,'task');await mkdir(cwd);
    const get=ctx.blobs.getIfExistsBounded.bind(ctx.blobs),source=await get('source',100*1024*1024);assert.ok(source);
    const damaged=source.subarray(0,100);input.materials[0]!.pin.sha256=digest(damaged);
    ctx.blobs.getIfExistsBounded=async(key,max)=>key==='source'?damaged:get(key,max);
    let supplierCalls=0;
    const stage=fileAuthoringStage({load:async()=>input,model:options=>({name:'model_generation',run:async()=>{
      await options.fileWorkspace!.prepare(cwd);supplierCalls++;
      return {kind:'done',value:{synthetic:true}};
    }})});
    await assert.rejects(stage.run(ctx));assert.equal(supplierCalls,0);
    await assert.rejects(readFile(join(cwd,'scratch/.host-financial-occurrences.json')),{code:'ENOENT'});
  }finally{await rm(root,{recursive:true,force:true});}
});