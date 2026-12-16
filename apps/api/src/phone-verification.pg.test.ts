import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Pool } from 'pg';
import { createServer } from './server.js';
import { isolatedTestDatabase } from './test-database.js';
import type { VerificationSms } from './tencent-sms.js';
import { SIGNUP_TRIAL_POINTS } from '@bondbuddy/contracts';
import { creditBalance } from './billing.js';
import { digest } from './data.js';
const origin='http://phone.bondbuddy.test',password='Synthetic-account-password-2026',replacement='Synthetic-replaced-password-2026';
const connection=await isolatedTestDatabase(undefined,'phone-binding');
const jar=(r:any)=>{const cookies=(r.headers['set-cookie'] as string[]).map(x=>x.split(';')[0]);return {origin,cookie:cookies.join('; '),'x-bb-csrf':cookies.find(x=>x.startsWith('bb_csrf='))!.slice(8)};};
test('SMS is never a login method and missing configuration closes only SMS operations',async()=>{
 const app=createServer({allowedOrigin:origin,auth:{termsVersion:'synthetic-v1',phoneVerification:null}});
 try{
  for(const path of ['/auth/sms/challenges','/auth/phone/challenges','/auth/phone/login'])
   assert.equal((await app.inject({method:'POST',url:'/api/v1'+path,headers:{origin},payload:{phone:'13800000001',code:'123456'}})).statusCode,404);
  assert.equal((await app.inject({method:'POST',url:'/api/v1/auth/phone/recovery/challenges',headers:{origin},payload:{username:'synthetic',phone:'13800000001'}})).statusCode,503);
  const spec=(await app.inject('/openapi.json')).json(),recovery=spec.paths['/api/v1/auth/phone/recovery/challenges'].post;
  assert.deepEqual(recovery.security,[]);
  assert.equal(recovery.parameters.some((p:{name:string})=>p.name==='X-BB-CSRF'),false);
  assert.ok(spec.paths['/api/v1/account/phone'].post.parameters.some((p:{name:string})=>p.name==='X-BB-CSRF'));
 }finally{await app.close();}
});
test('real PostgreSQL: username login, unique phone binding, deferred welcome and purpose-bound password reset',{skip:!connection,timeout:120_000},async t=>{
 const pool=new Pool({connectionString:connection}),inbox=new Map<string,VerificationSms>();let fail=false;
 const auth={termsVersion:'synthetic-v1',phoneVerification:{codeSecret:'synthetic-phone-code-secret-at-least-32-bytes',transport:{async send(m:VerificationSms){inbox.set(m.challengeId,m);if(fail)throw Object.assign(new Error('synthetic SMS failure'),{providerCode:'LimitExceeded.PhoneNumberDailyLimit'});}}}};
 const app=createServer({pool,allowedOrigin:origin,auth}),restarted=createServer({pool,allowedOrigin:origin,auth});
 const post=(path:string,payload:unknown,headers:any={origin},server=app)=>server.inject({method:'POST',url:'/api/v1'+path,headers,payload:payload as any});
 const stageOne=createServer({pool,allowedOrigin:origin,auth:{termsVersion:'synthetic-v1',phoneVerification:null}});
 const register=async(username:string)=>{const r=await stageOne.inject({method:'POST',url:'/api/v1/auth/register',headers:{origin},payload:{username,password,phone:'13800000009',accepted_terms_version:'synthetic-v1'}});assert.equal(r.statusCode,201,r.body);return {username,id:r.json().user_id,headers:jar(r)};};
 const challenge=async(user:Awaited<ReturnType<typeof register>>,phone:string)=>{const r=await post('/account/phone/challenges',{phone,current_password:password},user.headers);assert.equal(r.statusCode,201,r.body);assert.deepEqual(Object.keys(r.json()).sort(),['challenge_id','expires_at','retry_after_seconds']);return inbox.get(r.json().challenge_id)!;};
 const binding=(m:VerificationSms)=>({phone:m.phone,challenge_id:m.challengeId,code:m.code,current_password:password});
 const age=()=>pool.query("UPDATE bb_phone_verification_challenges SET issued_at=now()-interval '61 seconds'");
 const welcomes=async(id:string)=>Number((await pool.query("SELECT count(*)::int n FROM bb_outbox WHERE event_type='user.registered' AND owner_user_id=$1",[id])).rows[0].n);
 try{
  const alice=await register('Alice_One'),bob=await register('Bob_Two');
  await t.test('username registration and ordinary login send no SMS and grant no welcome eligibility',async()=>{
   assert.deepEqual(await creditBalance(pool,alice.id),{available:0,frozen:0});assert.deepEqual(await creditBalance(pool,bob.id),{available:0,frozen:0});
   assert.equal(inbox.size,0);assert.equal(await welcomes(alice.id),0);assert.equal(await welcomes(bob.id),0);
   assert.equal((await pool.query('SELECT phone_reward_pending FROM bb_registration_events WHERE user_id=$1',[alice.id])).rows[0].phone_reward_pending,true);
   const login=await post('/auth/login',{username:'ALICE_ONE',password});assert.equal(login.statusCode,200);assert.equal(login.json().user_id,alice.id);
   assert.equal((await post('/auth/login',{username:'13800000001',password})).statusCode,422);
   assert.equal(inbox.size,0);
  });
  let first:VerificationSms;
  await t.test('binding requires session, CSRF, current password and the correct account/purpose; attempts survive restart',async()=>{
   assert.equal((await post('/account/phone/challenges',{phone:'13800000001',current_password:password})).statusCode,401);
   assert.equal((await post('/account/phone/challenges',{phone:'13800000001',current_password:'wrong'},alice.headers)).statusCode,403);
   assert.equal(inbox.size,0);
   first=await challenge(alice,'13800000001');
   assert.equal((await post('/account/phone/challenges',{phone:'+8613800000001',current_password:password},alice.headers,restarted)).statusCode,429);
   assert.equal((await post('/account/phone',binding(first),bob.headers)).statusCode,422);
   assert.equal((await post('/account/phone',binding(first),{...alice.headers,'x-bb-csrf':'wrong'})).statusCode,403);
   assert.equal((await post('/auth/phone/recovery/reset',{username:alice.username,phone:first.phone,challenge_id:first.challengeId,code:first.code,new_password:replacement})).statusCode,422,'an unbound phone cannot reset a password');
   const wrong=first.code==='000000'?'111111':'000000';
   for(let i=0;i<5;i++)assert.equal((await post('/account/phone',{...binding(first),code:wrong},alice.headers,i%2?restarted:app)).statusCode,422);
   assert.equal((await pool.query('SELECT attempts FROM bb_phone_verification_challenges WHERE id=$1',[first.challengeId])).rows[0].attempts,5);
   assert.equal((await post('/account/phone',binding(first),alice.headers)).statusCode,422);
  });
  await age();
  await t.test('parallel binding publishes welcome eligibility once, preserving the username and password login',async()=>{
   const m=await challenge(alice,'+8613800000001');
   const results=await Promise.all([post('/account/phone',binding(m),alice.headers),post('/account/phone',binding(m),alice.headers,restarted)]);
   assert.deepEqual(results.map(r=>r.statusCode).sort(),[200,409]);assert.equal(await welcomes(alice.id),1);assert.deepEqual(await creditBalance(pool,alice.id),{available:SIGNUP_TRIAL_POINTS,frozen:0});
   const profile=await app.inject({url:'/api/v1/account',headers:alice.headers});
   assert.equal(profile.json().username,'alice_one');assert.equal(profile.json().phone_verified,true);assert.equal(profile.json().self_service_recovery,'phone_sms');
   assert.equal(JSON.stringify(profile.json()).includes('13800000001'),false);
   const before=inbox.size;assert.equal((await post('/auth/login',{username:alice.username,password})).statusCode,200);assert.equal(inbox.size,before);
  });
  await age();
  await t.test('unknown or mismatched recovery requests are generic and send no SMS; reset cannot log in',async()=>{
   const before=inbox.size,unknown=await post('/auth/phone/recovery/challenges',{username:'unknown_user',phone:'13800000002'});
   assert.equal(unknown.statusCode,201);assert.equal(inbox.size,before);
   assert.deepEqual(Object.keys(unknown.json()).sort(),['challenge_id','expires_at','retry_after_seconds']);
   fail=true;
   const unavailable=await post('/auth/phone/recovery/challenges',{username:alice.username,phone:'13800000001'});
   fail=false;assert.equal(unavailable.statusCode,201,'provider failure must not disclose a matching account');
   assert.deepEqual(Object.keys(unavailable.json()).sort(),Object.keys(unknown.json()).sort());
   await age();
   const r=await post('/auth/phone/recovery/challenges',{username:alice.username,phone:'13800000001'});assert.equal(r.statusCode,201,r.body);
   const m=inbox.get(r.json().challenge_id)!;assert.equal(m.purpose,'password_reset');
   assert.equal((await post('/auth/phone/recovery/reset',{username:bob.username,phone:m.phone,challenge_id:m.challengeId,code:m.code,new_password:replacement})).statusCode,422);
   const reset=await post('/auth/phone/recovery/reset',{username:alice.username,phone:m.phone,challenge_id:m.challengeId,code:m.code,new_password:replacement});
   assert.equal(reset.statusCode,200,reset.body);assert.equal(reset.json().status,'password_reset');assert.ok(reset.json().sessions_revoked>=2);
   assert.equal(reset.json().session_status,undefined);assert.equal(reset.json().user_id,undefined);
   assert.ok((reset.headers['set-cookie'] as string[]).every(c=>c.includes('Max-Age=0')));
   assert.equal((await app.inject({url:'/api/v1/me',headers:alice.headers})).statusCode,401);
   assert.equal((await post('/auth/phone/recovery/reset',{username:alice.username,phone:m.phone,challenge_id:m.challengeId,code:m.code,new_password:replacement})).statusCode,422);
   assert.equal((await post('/auth/login',{username:alice.username,password})).statusCode,401);
   assert.equal((await post('/auth/login',{username:alice.username,password:replacement})).statusCode,200);
   assert.equal(await welcomes(alice.id),1);
  });
  await age();
  await t.test('closed phone identities cannot bind another account or earn another welcome event',async()=>{
   const logged=await post('/auth/login',{username:alice.username,password:replacement}),headers=jar(logged);
   const closed=await post('/account/closure',{confirm_username:alice.username,password:replacement},headers);assert.equal(closed.statusCode,200,closed.body);
   const m=await challenge(bob,'13800000001');assert.equal((await post('/account/phone',binding(m),bob.headers)).statusCode,409);
   assert.equal(await welcomes(bob.id),0);assert.equal(await welcomes(alice.id),1);assert.deepEqual(await creditBalance(pool,bob.id),{available:0,frozen:0});
  });
  await t.test('binding old accounts does not reissue historical welcome eligibility, even without an old outbox row',async()=>{
   const old=await register('Legacy_User');await pool.query('UPDATE bb_registration_events SET phone_reward_pending=false WHERE user_id=$1',[old.id]);
   const m=await challenge(old,'13800000003');assert.equal((await post('/account/phone',binding(m),old.headers)).statusCode,200);
   assert.equal(await welcomes(old.id),0);assert.deepEqual(await creditBalance(pool,old.id),{available:0,frozen:0});
  });
  await t.test('outbox failure rolls back phone, code consumption and welcome pending state',async()=>{
   const u=await register('Atomic_User'),m=await challenge(u,'13800000004');
   await pool.query("CREATE FUNCTION bb_phone_test_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.event_type='user.registered' THEN RAISE EXCEPTION 'synthetic phone outbox failure'; END IF; RETURN NEW; END $$");
   await pool.query('CREATE TRIGGER bb_phone_test_failure BEFORE INSERT ON bb_outbox FOR EACH ROW EXECUTE FUNCTION bb_phone_test_failure()');
   try{
    assert.equal((await post('/account/phone',binding(m),u.headers)).statusCode,500);
    assert.equal((await pool.query('SELECT phone_e164 FROM bb_users WHERE id=$1',[u.id])).rows[0].phone_e164,null);
    assert.equal((await pool.query('SELECT consumed_at FROM bb_phone_verification_challenges WHERE id=$1',[m.challengeId])).rows[0].consumed_at,null);
    assert.equal(await welcomes(u.id),0);
   }finally{await pool.query('DROP TRIGGER bb_phone_test_failure ON bb_outbox');await pool.query('DROP FUNCTION bb_phone_test_failure()');}
   assert.equal((await post('/account/phone',binding(m),u.headers)).statusCode,200);assert.equal(await welcomes(u.id),1);
  });
  await t.test('send failure, expiry, resend and global budgets fail closed across processes',async()=>{
   const u=await register('Limited_User');fail=true;
   const limited=await post('/account/phone/challenges',{phone:'13800000005',current_password:password},u.headers);fail=false;
   assert.equal(limited.statusCode,429);assert.equal(limited.json().code,'PHONE_CODE_DAILY_LIMIT');
   const failed=[...inbox.values()].at(-1)!;assert.equal((await post('/account/phone',binding(failed),u.headers)).statusCode,422);
   assert.equal((await post('/account/phone/challenges',{phone:'13800000005',current_password:password},u.headers,restarted)).statusCode,429);
   await age();const expired=await challenge(u,'13800000005');
   await pool.query("UPDATE bb_phone_verification_challenges SET expires_at=now()-interval '1 second' WHERE id=$1",[expired.challengeId]);
   assert.equal((await post('/account/phone',binding(expired),u.headers)).statusCode,422);
   await pool.query("INSERT INTO bb_phone_verification_challenges(id,phone_e164,purpose,source_hash,code_mac,expires_at,state) SELECT 'budget-'||i,'+8613900000000','password_reset',repeat('0',64),repeat('0',64),now()+interval '5 minutes','failed' FROM generate_series(1,500) i");
   const before=inbox.size;assert.equal((await post('/auth/phone/recovery/challenges',{username:'unknown_user',phone:'13800000009'})).statusCode,429);assert.equal(inbox.size,before);
   const audit=JSON.stringify((await pool.query('SELECT payload FROM bb_outbox')).rows);assert.equal(audit.includes(password),false);assert.equal(audit.includes(replacement),false);
  });
 }finally{await stageOne.close();await app.close();await restarted.close();await pool.end();}
});
