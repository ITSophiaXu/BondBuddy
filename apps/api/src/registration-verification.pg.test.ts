import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Pool } from 'pg';
import { createServer } from './server.js';
import { isolatedTestDatabase } from './test-database.js';
import type { VerificationSms } from './tencent-sms.js';
import { SIGNUP_TRIAL_POINTS, schemas } from '@bondbuddy/contracts';
import { Value } from '@sinclair/typebox/value';
import { creditBalance } from './billing.js';
const connection=await isolatedTestDatabase(undefined,'registration-verification');
const origin='http://registration-otp.test',password='Synthetic123',terms='synthetic-v1';
test('PostgreSQL: registration verifies username and unique phone before atomically creating the account and reward',{skip:!connection,timeout:120_000},async t=>{
 const pool=new Pool({connectionString:connection}),inbox=new Map<string,VerificationSms>();let failCode:string|undefined;
 const auth={termsVersion:terms,phoneVerification:{codeSecret:'synthetic-registration-secret-at-least-32-bytes',transport:{async send(m:VerificationSms){inbox.set(m.challengeId,m);if(failCode)throw Object.assign(new Error('synthetic'),{providerCode:failCode});}}}};
 const app=createServer({pool,allowedOrigin:origin,auth}),restart=createServer({pool,allowedOrigin:origin,auth});
 const post=(path:string,payload:unknown,server=app,headers:any={origin})=>server.inject({method:'POST',url:'/api/v1'+path,headers,payload:payload as any});
 const data=(username:string,phone:string)=>({username,phone,password,accepted_terms_version:terms});
 const issue=async(username:string,phone:string)=>{const r=await post('/auth/phone/registration/challenges',{username,phone,accepted_terms_version:terms});assert.equal(r.statusCode,201,r.body);assert.deepEqual(Object.keys(r.json()).sort(),['challenge_id','expires_at','retry_after_seconds']);return inbox.get(r.json().challenge_id)!;};
 const payload=(username:string,m:VerificationSms)=>({...data(username,m.phone),challenge_id:m.challengeId,code:m.code});
 const age=()=>pool.query("UPDATE bb_phone_verification_challenges SET issued_at=now()-interval '61 seconds'");
 const count=async(name:string)=>Number((await pool.query('SELECT count(*)::int n FROM bb_users WHERE username=$1',[name.toLowerCase()])).rows[0].n);
 const cookies=(r:any)=>({origin,cookie:(r.headers['set-cookie'] as string[]).map(x=>x.split(';')[0]).join('; ')});
 try{
  await t.test('public contract, same-origin and current agreement are enforced before sending',async()=>{
   const spec=(await app.inject('/openapi.json')).json().paths['/api/v1/auth/phone/registration/challenges'].post;
   assert.deepEqual(spec.security,[]);assert.equal(spec.parameters.some((p:any)=>p.name==='X-BB-CSRF'),false);
   const input={username:'new_user',phone:'13800000100',accepted_terms_version:terms};
   assert.equal((await post('/auth/phone/registration/challenges',input,app,{origin:'https://foreign.test'})).statusCode,403);
   assert.equal((await post('/auth/phone/registration/challenges',{...input,accepted_terms_version:'old'})).statusCode,422);
   assert.equal((await post('/auth/register',data('new_user',input.phone))).statusCode,422);
   assert.equal(inbox.size,0);assert.equal(await count('new_user'),0);
  });
  await t.test('a code cannot register a different username or phone, and failed attempts survive restart',async()=>{
   const m=await issue('Bound_Name','13800000101');assert.equal(m.purpose,'register_phone');
   assert.equal((await post('/auth/register',payload('Other_Name',m))).statusCode,422);
   assert.equal((await post('/auth/register',{...payload('Bound_Name',m),phone:'13800000102'})).statusCode,422);
   const wrong=m.code==='000000'?'111111':'000000';
   for(let i=0;i<5;i++)assert.equal((await post('/auth/register',{...payload('Bound_Name',m),code:wrong},i%2?restart:app)).statusCode,422);
   assert.equal((await pool.query('SELECT attempts FROM bb_phone_verification_challenges WHERE id=$1',[m.challengeId])).rows[0].attempts,5);
   assert.equal((await post('/auth/register',payload('Bound_Name',m))).statusCode,422);assert.equal(await count('bound_name'),0);
  });
  let registered:any,verified:VerificationSms;
  await t.test('parallel submissions create one verified identity, one grant and one welcome event',async()=>{
   verified=await issue('Verified_User','13800000103');
   const responses=await Promise.all([post('/auth/register',payload('VERIFIED_USER',verified)),post('/auth/register',payload('Verified_User',verified),restart)]);
   assert.deepEqual(responses.map(r=>r.statusCode).sort(),[201,422]);registered=responses.find(r=>r.statusCode===201)!;
   const id=registered.json().user_id,profile=(await app.inject({url:'/api/v1/account',headers:cookies(registered)})).json();
   assert.equal(profile.phone_verified,true);assert.equal(profile.phone_verification_available,true);assert.equal(profile.self_service_recovery,'phone_sms');
   assert.equal(JSON.stringify(profile).includes(verified.phone),false);assert.deepEqual(await creditBalance(pool,id),{available:SIGNUP_TRIAL_POINTS,frozen:0});
   assert.equal((await pool.query("SELECT count(*)::int n FROM bb_outbox WHERE event_type='user.registered' AND owner_user_id=$1",[id])).rows[0].n,1);
   assert.equal((await pool.query('SELECT phone_reward_pending FROM bb_registration_events WHERE user_id=$1',[id])).rows[0].phone_reward_pending,false);
   const before=inbox.size;assert.equal((await post('/auth/login',{username:'verified_user',password})).statusCode,200);assert.equal(inbox.size,before);
   assert.equal((await post('/auth/phone/registration/challenges',{username:'different_user',phone:verified.phone,accepted_terms_version:terms})).statusCode,409);assert.equal(inbox.size,before);
  });
  await t.test('registration codes cannot reset passwords; registered verified phones can recover without auto-login',async()=>{
   const newPassword='Replacement123';
   const reset={username:'verified_user',phone:verified.phone,challenge_id:verified.challengeId,code:verified.code,new_password:newPassword};
   assert.equal((await post('/auth/phone/recovery/reset',reset)).statusCode,422);await age();
   const issued=await post('/auth/phone/recovery/challenges',{username:'verified_user',phone:verified.phone});assert.equal(issued.statusCode,201,issued.body);
   const m=inbox.get(issued.json().challenge_id)!;
   const result=await post('/auth/phone/recovery/reset',{...reset,challenge_id:m.challengeId,code:m.code});assert.equal(result.statusCode,200,result.body);assert.ok(result.json().sessions_revoked>=2);assert.equal(result.json().session_status,undefined);
   assert.equal((await app.inject({url:'/api/v1/me',headers:cookies(registered)})).statusCode,401);
   assert.equal((await post('/auth/login',{username:'verified_user',password})).statusCode,401);
   assert.equal((await post('/auth/login',{username:'verified_user',password:newPassword})).statusCode,200);
  });
  await t.test('expired, superseded and provider-failed codes create no account; errors retain only safe provider code',async()=>{
   const expired=await issue('Expired_User','13800000104');await pool.query("UPDATE bb_phone_verification_challenges SET expires_at=now()-interval '1 second' WHERE id=$1",[expired.challengeId]);
   assert.equal((await post('/auth/register',payload('Expired_User',expired))).statusCode,422);await age();
   const old=await issue('Resend_User','13800000105');await age();const latest=await issue('Resend_User','13800000105');
   assert.equal((await post('/auth/register',payload('Resend_User',old))).statusCode,422);assert.equal((await post('/auth/register',payload('Resend_User',latest))).statusCode,201);
   failCode='FailedOperation.InsufficientBalance';const bad=await post('/auth/phone/registration/challenges',{username:'Failed_User',phone:'13800000106',accepted_terms_version:terms});failCode=undefined;assert.equal(bad.statusCode,503);
   const m=[...inbox.values()].at(-1)!;assert.equal((await post('/auth/register',payload('Failed_User',m))).statusCode,422);
   assert.equal((await pool.query('SELECT provider_error_code FROM bb_phone_verification_challenges WHERE id=$1',[m.challengeId])).rows[0].provider_error_code,'FailedOperation.InsufficientBalance');
   assert.equal(await count('expired_user'),0);assert.equal(await count('failed_user'),0);
  });
  await t.test('provider daily quota returns a declared 429 without creating an account or a usable code',async()=>{
   failCode='LimitExceeded.PhoneNumberDailyLimit';
   let result;try{result=await post('/auth/phone/registration/challenges',{username:'Daily_Limited_User',phone:'13800000110',accepted_terms_version:terms});}finally{failCode=undefined;}
   assert.equal(result!.statusCode,429,result!.body);assert.equal(result!.json().code,'PHONE_CODE_DAILY_LIMIT');
   assert.equal(result!.body.includes('LimitExceeded.PhoneNumberDailyLimit'),false);
   assert.equal(Value.Check(schemas.Error,result!.json()),true,'public quota response matches the declared error contract');
   const m=[...inbox.values()].at(-1)!;assert.equal((await post('/auth/register',payload('Daily_Limited_User',m))).statusCode,422);
   assert.equal(await count('daily_limited_user'),0);assert.equal((await pool.query('SELECT state FROM bb_phone_verification_challenges WHERE id=$1',[m.challengeId])).rows[0].state,'failed');
  });
  await t.test('outbox failures roll back account, credits and successful code consumption together',async()=>{
   const m=await issue('Atomic_Signup','13800000107');
   await pool.query("CREATE FUNCTION bb_otp_test_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.event_type='user.registered' THEN RAISE EXCEPTION 'synthetic'; END IF; RETURN NEW; END $$");
   await pool.query('CREATE TRIGGER bb_otp_test_failure BEFORE INSERT ON bb_outbox FOR EACH ROW EXECUTE FUNCTION bb_otp_test_failure()');
   try{assert.equal((await post('/auth/register',payload('Atomic_Signup',m))).statusCode,500);assert.equal(await count('atomic_signup'),0);assert.equal((await pool.query('SELECT consumed_at FROM bb_phone_verification_challenges WHERE id=$1',[m.challengeId])).rows[0].consumed_at,null);}
   finally{await pool.query('DROP TRIGGER bb_otp_test_failure ON bb_outbox');await pool.query('DROP FUNCTION bb_otp_test_failure()');}
   assert.equal((await post('/auth/register',payload('Atomic_Signup',m))).statusCode,201);
  });
  await t.test('closed phone identities remain reserved and cannot obtain another registration reward',async()=>{
   const logged=await post('/auth/login',{username:'verified_user',password:'Replacement123'}),headers=cookies(logged);
   const csrf=(logged.headers['set-cookie'] as string[]).find(x=>x.startsWith('bb_csrf='))!.split(';')[0].slice(8);
   assert.equal((await post('/account/closure',{confirm_username:'verified_user',password:'Replacement123'},app,{...headers,'x-bb-csrf':csrf})).statusCode,200);
   assert.equal((await post('/auth/phone/registration/challenges',{username:'closed_retry',phone:verified.phone,accepted_terms_version:terms})).statusCode,409);
  });
  await t.test('two separately issued codes racing for one phone cannot create two accounts or rewards',async()=>{
   const first=await issue('Phone_Race_One','13800000109');await age();const second=await issue('Phone_Race_Two','13800000109');
   const results=await Promise.all([post('/auth/register',payload('Phone_Race_One',first)),post('/auth/register',payload('Phone_Race_Two',second),restart)]);
   assert.deepEqual(results.map(r=>r.statusCode).sort(),[201,409]);
   assert.equal(await count('phone_race_one')+await count('phone_race_two'),1);
  });
  await t.test('per-phone cooldown is shared across registration, binding and recovery, including another process',async()=>{
   await issue('Limited_Signup','13800000108');const before=inbox.size;
   assert.equal((await post('/auth/phone/registration/challenges',{username:'another_name',phone:'+8613800000108',accepted_terms_version:terms},restart)).statusCode,429);assert.equal(inbox.size,before);
  });
 }finally{await app.close();await restart.close();await pool.end();}
});
