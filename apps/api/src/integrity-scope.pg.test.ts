// Real PostgreSQL/API, synthetic users and jobs; no worker/model calls.
import assert from 'node:assert/strict';
import test from 'node:test';
import {Pool} from 'pg';
import {INTEGRITY_PRICE,INTEGRITY_SELECTABLE_SITES,LEGACY_INTEGRITY_PRICE,IntegrityInputSchema} from '@bondbuddy/contracts';
import {Value} from '@sinclair/typebox/value';
import {createServer} from './server.js';
import {transaction,uid} from './data.js';
import {grantCredits,creditBalance} from './billing.js';
import {auditCredits} from './billing-audit.js';
import {isolatedTestDatabase} from './test-database.js';
const database=await isolatedTestDatabase(undefined,'integrity-fixed-price');
for(const commercial of [false,true])test(`integrity fixed 22738 ignores commercial and scope size; retry and failure preserve wallet (${commercial})`,{skip:!database},async()=>{
 const pool=new Pool({connectionString:database}),owner=uid(),project=uid();
 const app=createServer({pool,enableOutcomePricing:commercial,paymentProviders:[],principal:async()=>({userId:owner,csrfVerified:true}),allowedOrigin:'http://fixed.test'});
 const send=(path:string,payload:unknown)=>app.inject({method:'POST',url:`/api/v1/projects/${project}/integrity/${path}`,payload:payload as any,headers:{origin:'http://fixed.test'}});
 try{
  await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'fixed_'+owner.replaceAll('-','').slice(0,20)]);
  await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'Synthetic integrity','update')",[project,owner]);
  let revision=0;
  for(const count of [1,5]){
   const draft={subjects:Array.from({length:count},(_,i)=>({id:'subject-'+i,kind:'company',name:'Synthetic company '+i,identifier:'',role:'issuer',province:'',city:''})),site_ids:INTEGRITY_SELECTABLE_SITES.map(s=>s.id),notes:''};
   const saved=await send('draft',{expected_revision:revision,draft});assert.equal(saved.statusCode,200,saved.body);revision++;
   const q=await send('quote',{expected_revision:revision});assert.equal(q.statusCode,200,q.body);
   assert.deepEqual(q.json(),{points:'22738',price_version:INTEGRITY_PRICE.version});
  }
  const request={request_id:uid(),expected_revision:revision,expected_points:'22738',price_version:INTEGRITY_PRICE.version};
  const stale=await send('runs',{...request,expected_points:'5000',price_version:LEGACY_INTEGRITY_PRICE.version});assert.equal(stale.statusCode,409,stale.body);
  await transaction(pool,c=>grantCredits(c,{owner,source:'existing_grant',key:uid(),points:50000,expiresAt:null,actor:'synthetic',reason:'Isolated test only'}));
  const started=await send('runs',request);assert.equal(started.statusCode,200,started.body);const run=started.json().run_id;
  const replay=await send('runs',request);assert.equal(replay.json().run_id,run);
  assert.deepEqual(await creditBalance(pool,owner),{available:27262,frozen:22738});assert.equal((await auditCredits(pool,owner)).consistent,true);
  const row=(await pool.query('SELECT manifest FROM bb_integrity_runs WHERE run_id=$1',[run])).rows[0];
  assert.ok(Value.Check(IntegrityInputSchema,{...row.manifest,price_version:LEGACY_INTEGRITY_PRICE.version,points:5000}),'legacy stored manifests stay readable');
  await pool.query("UPDATE bb_runs SET state='failed' WHERE id=$1",[run]);assert.deepEqual(await creditBalance(pool,owner),{available:50000,frozen:0});
  assert.equal((await auditCredits(pool,owner)).consistent,true);
 }finally{await app.close();await pool.end();}
});
