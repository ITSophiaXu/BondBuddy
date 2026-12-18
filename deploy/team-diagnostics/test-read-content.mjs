// Offline boundary checks. No application credentials, storage or model requests.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import vm from 'node:vm';

const source = await readFile(new URL('./read-content.mjs', import.meta.url), 'utf8');
const secret = 'synthetic-only-provider-key';
const text = `Synthetic saved content 中文 ${secret}`;
const bytes = Buffer.from(text);
const sha = createHash('sha256').update(bytes).digest('hex');
const base = {kind:'prompt',key:'snapshot',owner_user_id:'owner',project_id:'project',run_id:'run',attempt_id:'attempt',object_key:'users/owner/projects/project/snapshots/snapshot',sha256:sha,byte_size:bytes.length};

async function execute(row=base, options={}) {
  let stdout='',stderr=''; const reads=[];
  const env = {API_KEY:secret,...options.env};
  const process = {argv:['node','-',JSON.stringify(row)],env,exitCode:0,
    stdout:{write:value=>{stdout+=value;}},stderr:{write:value=>{stderr+=value;}}};
  const sdk = {BlobServiceClient:{fromConnectionString:()=>({getContainerClient:container=>({getBlockBlobClient:key=>({
    async getProperties(){reads.push({backend:'azure',container,key});return {contentLength:options.declaredSize??bytes.length,etag:'saved-etag'};},
    async download(offset,count,settings){reads.push({offset,count,ifMatch:settings.conditions.ifMatch});return {readableStreamBody:(async function*(){yield options.storedBytes??bytes;})()};}
  })})})}};
  const context = vm.createContext({process,Buffer,AbortController,
    setTimeout:options.timeout?(fn=>{queueMicrotask(fn);return 1;}):setTimeout,
    clearTimeout:options.timeout?(()=>{}):clearTimeout});
  const builtins = {
    'node:module':{createRequire:()=>name=>{assert.equal(name,'@azure/storage-blob');return sdk;}},
    'node:crypto':{createHash}
  };
  async function moduleFor(exports) {
    const module = new vm.SyntheticModule(Object.keys(exports),function(){for(const [key,value] of Object.entries(exports))this.setExport(key,value);},{context});
    await module.link(()=>{});await module.evaluate();return module;
  }
  const module = new vm.SourceTextModule(source,{context,importModuleDynamically:async specifier=>{
    assert.equal(specifier,'/app/apps/api/dist/storage-provider.js');
    if(options.missingModule)throw new Error('module unavailable '+secret);
    return moduleFor({privateBlobsFromEnv:()=>options.missingConfig?null:{getIfExistsBounded:async(key,maxBytes)=>{
      reads.push({backend:'cos',key,maxBytes});
      if(options.storageError)throw new Error('storage error '+secret);
      if(options.timeout)return new Promise(()=>{});
      return options.storedBytes===undefined?bytes:options.storedBytes;
    }}});
  }});
  await module.link(specifier=>moduleFor(builtins[specifier]));
  await module.evaluate();
  return {stdout,stderr,code:process.exitCode,reads};
}

const checks=[];
async function pass(name, fn){await fn();checks.push(name);}
const clean = text.replace(secret,'[redacted]');
for(const kind of ['prompt','result','exec','hashed-exec']) {
  const row = {...base,kind:kind==='hashed-exec'?'exec':kind};
  row.object_key='users/owner/projects/project/'+(kind==='prompt'?'snapshots/snapshot':kind==='result'?`provider-results/attempt-${sha}.json`:`runs/run/attempts/attempt/${kind==='hashed-exec'?`exec-${sha}.log`:'exec.log'}`);
  for(const provider of ['azure','cos'])await pass(`${provider} ${kind} content and credential redaction`,async()=>{
    const result=await execute(row,{env:{BB_STORAGE_PROVIDER:provider,BB_STORAGE_CONTAINER:'configured-container'}});
    assert.equal(result.code,0);assert.equal(result.stdout,clean);assert.equal(result.stderr,'');
    if(provider==='azure'){assert.equal(result.reads[0].container,'configured-container');assert.equal(result.reads[1].ifMatch,'saved-etag');}
    else assert.equal(result.reads[0].maxBytes,row.kind==='exec'?20*1024*1024:10*1024*1024);
  });
}
await pass('legacy Azure provider/container defaults',async()=>{const r=await execute();assert.equal(r.code,0);assert.equal(r.reads[0].container,'bondbuddy-private');});
for(const [name,row] of [
  ['different owner path',{...base,object_key:'users/other/projects/project/snapshots/snapshot'}],
  ['path traversal',{...base,object_key:'users/owner/projects/project/snapshots/../secret'}],
  ['invalid owner',{...base,owner_user_id:'../owner'}],
  ['unrecognized kind',{...base,kind:'file'}],
  ['exec file hash mismatch',{...base,kind:'exec',object_key:'users/owner/projects/project/runs/run/attempts/attempt/exec-'+ '0'.repeat(64)+'.log'}],
  ['invalid declared size',{...base,byte_size:-1}],
  ['non-integer declared size',{...base,byte_size:'1.5'}]
])await pass('deny '+name+' before reading storage',async()=>{const r=await execute(row,{env:{BB_STORAGE_PROVIDER:'cos'}});assert.equal(r.code,2);assert.equal(r.stdout,'');assert.equal(r.reads.length,0);});
for(const [name,options] of [
  ['missing COS runtime module',{missingModule:true}],
  ['missing COS configuration',{missingConfig:true}],
  ['COS storage failure',{storageError:true}],
  ['missing object',{storedBytes:null}],
  ['changed object',{storedBytes:Buffer.from('different saved bytes')}],
  ['bounded size exceeded',{storedBytes:Buffer.alloc(10*1024*1024+1)}],
  ['storage timeout',{timeout:true}]
])await pass('fail closed: '+name,async()=>{const r=await execute(base,{env:{BB_STORAGE_PROVIDER:'cos'},...options});assert.equal(r.code,2);assert.equal(r.stdout,'');assert.equal(r.stderr,'CONTENT_UNAVAILABLE_OR_INTEGRITY_FAILED\n');assert(!r.reads.some(x=>x.backend==='azure'));});
await pass('unknown provider never falls back to Azure',async()=>{const r=await execute(base,{env:{BB_STORAGE_PROVIDER:'unknown'}});assert.equal(r.code,2);assert.equal(r.reads.length,0);});
await pass('COS exact saved byte size checked independently of hash',async()=>{const r=await execute({...base,byte_size:bytes.length+1},{env:{BB_STORAGE_PROVIDER:'cos'}});assert.equal(r.code,2);assert.equal(r.stdout,'');});
await pass('Azure oversized properties reject before download',async()=>{const r=await execute(base,{declaredSize:10*1024*1024+1});assert.equal(r.code,2);assert.equal(r.reads.length,1);});
await pass('Azure changed response size fails closed',async()=>{const r=await execute(base,{storedBytes:Buffer.concat([bytes,Buffer.from('extra')])});assert.equal(r.code,2);assert.equal(r.stdout,'');});
console.log(JSON.stringify({passed:true,tests:checks.length,checks,externalRequests:0},null,2));
