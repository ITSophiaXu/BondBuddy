// Exercise the installed PL/pgSQL guard itself in private per-case schemas.
// This is a guard contract suite, not a model/payment/end-to-end billing test.
import assert from 'node:assert/strict';
import test from 'node:test';
import {randomUUID} from 'node:crypto';
import {Pool,type PoolClient} from 'pg';
import {isolatedTestDatabase} from './test-database.js';
const database=await isolatedTestDatabase(undefined,'usage-automatic-scope');
type Options={policy?:string;points?:number;cap?:string|null;snapshotMismatch?:boolean;legacyQuote?:boolean;missingCap?:boolean;missingReservation?:boolean;foreignScope?:boolean;wrongInput?:boolean;duplicate?:boolean};
async function scenario(c:PoolClient,o:Options){
 const schema='synthetic_guard_'+randomUUID().replaceAll('-','');
 const definition=(await c.query("SELECT pg_get_functiondef('public.bb_automatic_scope_run_guard()'::regprocedure) definition")).rows[0].definition as string;
 await c.query(`CREATE SCHEMA ${schema}; SET LOCAL search_path TO ${schema},pg_catalog;
 CREATE TABLE bb_scope_quotations(id text,owner_user_id text,project_id text,automatic_price jsonb,amount_fen bigint);
 CREATE TABLE bb_runs(id text,owner_user_id text,project_id text,input_revision integer,input_hash text,reservation_id text,state text);
 CREATE TABLE bb_credit_reservations(id text,owner_user_id text,run_id text,quote_id text,points bigint,billing_policy text,usage_snapshot jsonb,state text);
 CREATE TABLE bb_credit_quotes(id text,owner_user_id text,project_id text,input_revision integer,input_hash text,scope_quote_id text,usage_snapshot jsonb);
 CREATE TABLE bb_automatic_scope_runs(owner_user_id text,scope_quote_id text,run_id text);
 CREATE FUNCTION bb_commerce_scope_source_quotes(owner_id text,scope_id text,run_id text) RETURNS TABLE(quote_id text) LANGUAGE sql AS $$
 SELECT q.id FROM bb_credit_quotes q JOIN bb_runs r ON r.id=run_id AND r.owner_user_id=owner_id
 WHERE q.owner_user_id=owner_id AND q.scope_quote_id=scope_id AND q.project_id=r.project_id
 AND q.input_revision=r.input_revision AND q.input_hash=r.input_hash $$;`);
 await c.query(definition.replace('public.bb_automatic_scope_run_guard()',`${schema}.bb_automatic_scope_run_guard()`));
 await c.query(`CREATE TRIGGER exact_scope BEFORE INSERT ON bb_automatic_scope_runs FOR EACH ROW EXECUTE FUNCTION bb_automatic_scope_run_guard()`);
 const snapshot:Record<string,unknown>={version:'synthetic-only',cap_points:o.cap===undefined?null:o.cap};if(o.missingCap)delete snapshot.cap_points;
 const policy=o.policy??'llm_usage_markup_v1',points=o.points??0;
 await c.query("INSERT INTO bb_scope_quotations VALUES('scope',$1,'project','{}',8864)",[o.foreignScope?'foreign-owner':'owner']);
 await c.query("INSERT INTO bb_runs VALUES('run','owner','project',1,'hash',$1,'queued')",[o.missingReservation?null:'hold']);
 await c.query("INSERT INTO bb_credit_quotes VALUES('quote','owner','project',1,$1,'scope',$2)",[o.wrongInput?'different-input':'hash',o.snapshotMismatch?{...snapshot,version:'other-accepted-terms'}:snapshot]);
 await c.query("INSERT INTO bb_credit_reservations VALUES('hold','owner','run','quote',$1,$2,$3,'held')",[points,policy,policy==='llm_usage_markup_v1'?snapshot:null]);
 if(o.legacyQuote)await c.query('ALTER TABLE bb_credit_quotes DROP COLUMN usage_snapshot');
 if(o.duplicate){
  await c.query("INSERT INTO bb_runs VALUES('prior','owner','project',1,'hash','prior-hold','queued')");
  await c.query("INSERT INTO bb_credit_reservations VALUES('prior-hold','owner','prior','quote',0,'llm_usage_markup_v1',$1,'held')",[snapshot]);
  await c.query("INSERT INTO bb_automatic_scope_runs VALUES('owner','scope','prior')");
 }
 return ()=>c.query("INSERT INTO bb_automatic_scope_runs VALUES('owner','scope','run')");
}
const cases:Array<{name:string;o:Options;ok:boolean}>=[
 {name:'fixed exact source price is preserved',o:{policy:'on_delivery',points:8864},ok:true},
 {name:'fixed zero is rejected',o:{policy:'on_delivery'},ok:false},
 {name:'uncapped usage starts with zero',o:{},ok:true},
 {name:'capped usage matches its own cap',o:{cap:'1000',points:1000},ok:true},
 {name:'legacy capped quote schema remains compatible',o:{cap:'1000',points:1000,legacyQuote:true},ok:true},
 {name:'usage hold must match cap',o:{cap:'1000',points:999},ok:false},
 {name:'uncapped usage cannot claim a fixed-price hold',o:{points:8864},ok:false},
 {name:'capped usage cannot exceed its source quote',o:{cap:'8865',points:8865},ok:false},
 {name:'missing cap cannot authorize a hold',o:{missingCap:true},ok:false},
 {name:'accepted snapshot must match exactly',o:{snapshotMismatch:true},ok:false},
 {name:'missing reservation is rejected',o:{missingReservation:true},ok:false},
 {name:'foreign scope is rejected',o:{foreignScope:true},ok:false},
 {name:'wrong input quote is rejected',o:{wrongInput:true},ok:false},
 {name:'duplicate active scope is rejected',o:{duplicate:true},ok:false},
];
for(const {name,o,ok}of cases)test(name,{skip:!database},async()=>{
 const p=new Pool({connectionString:database}),c=await p.connect();
 try{await c.query('BEGIN');const bind=await scenario(c,o);
  if(ok){await bind();assert.equal((await c.query('SELECT count(*)::int n FROM bb_automatic_scope_runs')).rows[0].n,1);}
  else await assert.rejects(bind,{code:'23514'});
 }finally{await c.query('ROLLBACK');c.release();await p.end();}
});