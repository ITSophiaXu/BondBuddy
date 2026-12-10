import assert from 'node:assert/strict';
import test from 'node:test';
import {randomUUID} from 'node:crypto';
import {Pool} from 'pg';
import {UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR} from '@bondbuddy/contracts';
import {createServer} from './server.js';
import {isolatedTestDatabase} from './test-database.js';
import {inputManifestHash} from './production-rule-pin.js';

const connection=await isolatedTestDatabase(undefined,'required-update-financial');
test('real PostgreSQL admission rejects missing reports at lock, quote and execute without runs or credit holds', {skip:!connection},async()=>{
  const pool=new Pool({connectionString:connection}),owner=randomUUID(),origin='http://bondbuddy.test';
  const app=createServer({pool,enablePaidAuthoring:true,enableSyntheticQueue:true,allowedOrigin:origin,principal:async()=>({userId:owner,csrfVerified:true})});
  const send=(url:string,payload:unknown)=>app.inject({method:'POST',url,headers:{origin},payload:payload as any});
  const reject=(r:Awaited<ReturnType<typeof send>>)=>{assert.equal(r.statusCode,422,r.body);assert.deepEqual(r.json().field_errors,[UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR]);};
  try{
    await pool.query('INSERT INTO bb_users(id,phone_e164) VALUES($1,$2)',[owner,'+8613999912008']);
    const created=await send('/api/v1/projects',{name:'Synthetic missing financial report',kind:'update',issuer_name:null,market:null,offering:null});
    assert.equal(created.statusCode,201,created.body);const p=created.json(),path=`/api/v1/projects/${p.project_id}`;
    reject(await send(path+'/input-revisions',{draft_revision:p.draft_revision,material_versions:[],requirement_message_ids:[]}));
    assert.equal((await pool.query('SELECT count(*)::int n FROM bb_input_revisions WHERE project_id=$1',[p.project_id])).rows[0].n,0);
    // A pre-fix immutable snapshot cannot bypass the new financial-report admission.
    const manifest={draft_revision:p.draft_revision,name:p.name,kind:p.kind,issuer_name:null,market:null,offering:null,
      update_details:p.update_details,materials:[],requirement_message_ids:[],prospectus_selection:{revision:0,version_id:null}};
    const hash=inputManifestHash(manifest);
    await pool.query(`INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids)
      VALUES($1,1,$2,$3,$4,$5,'[]','[]')`,[p.project_id,owner,p.draft_revision,hash,manifest]);
    await pool.query('UPDATE bb_projects SET latest_input_revision=1 WHERE id=$1',[p.project_id]);
    reject(await send(path+'/credit-quote',{input_revision:1,input_hash:hash}));
    reject(await send('/api/v1/runs/execute',{execution_request_id:randomUUID(),project_id:p.project_id,input_revision:1,input_hash:hash,
      task_kind:'update',input_manifest_ref:hash,storage_origin:'cloud',workspace_id:p.project_id}));
    for(const table of ['bb_runs','bb_credit_reservations','bb_credit_quotes'])
      assert.equal((await pool.query(`SELECT count(*)::int n FROM ${table} WHERE owner_user_id=$1`,[owner])).rows[0].n,0);
  }finally{await app.close();await pool.end();}
});

test('only owner-verified selected persisted report versions satisfy new input admission', {skip:!connection},async()=>{
  const pool=new Pool({connectionString:connection}),owner=randomUUID(),origin='http://bondbuddy.test';
  const app=createServer({pool,allowedOrigin:origin,principal:async()=>({userId:owner,csrfVerified:true})});
  const send=(url:string,payload:unknown)=>app.inject({method:'POST',url,headers:{origin},payload:payload as any});
  try{
    await pool.query('INSERT INTO bb_users(id,phone_e164) VALUES($1,$2)',[owner,'+8613999912009']);
    for(const role of ['notes','accountDetails','audit','financial','interimFinancial']){
      const made=await send('/api/v1/projects',{name:'Synthetic report role '+role,kind:'update',issuer_name:null,market:null,offering:null});
      assert.equal(made.statusCode,201,made.body);const p=made.json(),upload=randomUUID(),material=randomUUID();
      const objectKey=`users/${owner}/projects/${p.project_id}/materials/${material}`;
      await pool.query(`INSERT INTO bb_uploads(id,owner_user_id,project_id,filename,declared_media_type,byte_size,sha256,role,object_key,expires_at,state)
        VALUES($1,$2,$3,'synthetic.txt','text/plain',10,$4,$5,$6,now()+interval '1 hour','completed')`,[upload,owner,p.project_id,'a'.repeat(64),role,objectKey]);
      await pool.query(`INSERT INTO bb_material_versions(id,version,owner_user_id,project_id,upload_id,role,filename,media_type,byte_size,sha256,object_key,state)
        VALUES($1,1,$2,$3,$4,$5,'synthetic.txt','text/plain',10,$6,$7,'persisted')`,[material,owner,p.project_id,upload,role,'a'.repeat(64),objectKey]);
      const input={draft_revision:p.draft_revision,material_versions:[{material_id:material,material_version:1}],requirement_message_ids:[]};
      const locked=await send(`/api/v1/projects/${p.project_id}/input-revisions`,input);
      if(['notes','accountDetails'].includes(role)){assert.equal(locked.statusCode,422,locked.body);assert.deepEqual(locked.json().field_errors,[UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR]);}
      else{
        assert.equal(locked.statusCode,201,locked.body);
        const omitted=await send(`/api/v1/projects/${p.project_id}/input-revisions`,{...input,material_versions:[]});
        assert.equal(omitted.statusCode,422,omitted.body);
        await pool.query('UPDATE bb_material_versions SET deleted_at=now() WHERE id=$1',[material]);
        const deleted=await send(`/api/v1/projects/${p.project_id}/input-revisions`,input);
        assert.equal(deleted.statusCode,404,deleted.body);
      }
    }
  }finally{await app.close();await pool.end();}
});
