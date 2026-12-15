import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Pool } from 'pg';
import { createServer } from './server.js';
import { isolatedTestDatabase } from './test-database.js';
import type { RegistrationSms } from './tencent-sms.js';
import { digest } from './data.js';

const origin='http://phone.bondbuddy.test',password='Synthetic-phone-password-2026';
const connection=await isolatedTestDatabase(undefined,'phone-registration');

test('phone registration is closed without a configured transport and old username signup cannot bypass it',async()=>{
  const app=createServer({allowedOrigin:origin,auth:{termsVersion:'synthetic-v1',phoneRegistration:null}});
  try{
    const challenge=await app.inject({method:'POST',url:'/api/v1/auth/phone/challenges',headers:{origin},payload:{phone:'13800000001'}});
    assert.equal(challenge.statusCode,503,challenge.body);
    assert.equal((await app.inject({method:'POST',url:'/api/v1/auth/register',headers:{origin},payload:{username:'free_points',password,accepted_terms_version:'synthetic-v1'}})).statusCode,422);
    const spec=(await app.inject('/openapi.json')).json();
    const operation=spec.paths['/api/v1/auth/phone/challenges'].post;
    assert.deepEqual(operation.security,[]);
    assert.equal(operation.parameters.some((p:{name:string})=>p.name==='X-BB-CSRF'),false);
  }finally{await app.close();}
});

test('real PostgreSQL enforces single-use phone verification, limits and account lifecycle',{skip:!connection,timeout:120_000},async t=>{
  const pool=new Pool({connectionString:connection});
  const delivered=new Map<string,RegistrationSms>();let fail=false;
  const auth={termsVersion:'synthetic-v1',phoneRegistration:{codeSecret:'synthetic-code-secret-at-least-32-bytes',transport:{async send(message:RegistrationSms){delivered.set(message.challengeId,message);if(fail)throw new Error('synthetic provider failure');}}}};
  const app=createServer({pool,allowedOrigin:origin,auth});
  const restarted=createServer({pool,allowedOrigin:origin,auth});
  const post=(path:string,payload:unknown,server=app)=>server.inject({method:'POST',url:'/api/v1'+path,headers:{origin},payload:payload as any});
  const challenge=async(phone:string)=>{const r=await post('/auth/phone/challenges',{phone});assert.equal(r.statusCode,201,r.body);assert.deepEqual(Object.keys(r.json()).sort(),['challenge_id','expires_at','retry_after_seconds']);return delivered.get(r.json().challenge_id)!;};
  const body=(m:RegistrationSms)=>({phone:m.phone,challenge_id:m.challengeId,code:m.code,password,accepted_terms_version:'synthetic-v1'});
  const resetLimits=()=>pool.query('TRUNCATE bb_phone_registration_challenges');
  const initialUsers=Number((await pool.query('SELECT count(*)::int n FROM bb_users')).rows[0].n);
  try{
    await t.test('missing, wrong-number, expired and exhausted challenges create no accounts',async()=>{
      assert.equal((await post('/auth/register',{phone:'13800000001',challenge_id:'missing',code:'123456',password,accepted_terms_version:'synthetic-v1'})).statusCode,422);
      const m=await challenge('13800000001'),wrong=m.code==='000000'?'111111':'000000';
      assert.equal((await post('/auth/register',{...body(m),phone:'13800000002'})).statusCode,422);
      for(let i=0;i<5;i++)assert.equal((await post('/auth/register',{...body(m),code:wrong},i%2?restarted:app)).statusCode,422);
      assert.equal((await pool.query('SELECT attempts FROM bb_phone_registration_challenges WHERE id=$1',[m.challengeId])).rows[0].attempts,5);
      assert.equal((await post('/auth/register',body(m))).statusCode,422);
      const expired=await challenge('13800000002');
      await pool.query("UPDATE bb_phone_registration_challenges SET expires_at=now()-interval '1 second' WHERE id=$1",[expired.challengeId]);
      assert.equal((await post('/auth/register',body(expired))).statusCode,422);
      assert.equal((await pool.query('SELECT count(*)::int n FROM bb_users')).rows[0].n,initialUsers);
    });
    await resetLimits();
    await t.test('resends invalidate the old code; send reservations and failures survive API restarts',async()=>{
      const m=await challenge('13800000003');
      assert.equal((await post('/auth/phone/challenges',{phone:'+8613800000003'},restarted)).statusCode,429);
      await pool.query("UPDATE bb_phone_registration_challenges SET issued_at=now()-interval '61 seconds' WHERE id=$1",[m.challengeId]);
      const fresh=await challenge('13800000003');
      assert.equal((await post('/auth/register',body(m))).statusCode,422);
      assert.equal((await post('/auth/register',{...body(fresh),accepted_terms_version:'old'})).statusCode,422);
      fail=true;
      assert.equal((await post('/auth/phone/challenges',{phone:'13800000004'})).statusCode,503);fail=false;
      const failed=[...delivered.values()].at(-1)!;
      assert.equal((await post('/auth/register',body(failed))).statusCode,422);
      assert.equal((await post('/auth/phone/challenges',{phone:'13800000004'},restarted)).statusCode,429);
      const requests=await Promise.all([post('/auth/phone/challenges',{phone:'13800000005'}),post('/auth/phone/challenges',{phone:'13800000005'},restarted)]);
      assert.deepEqual(requests.map(r=>r.statusCode).sort(),[201,429]);
    });
    await resetLimits();
    await t.test('parallel submissions create one account/event, preserve password tools, and closure never frees the phone',async()=>{
      const m=await challenge('13800000006');
      const results=await Promise.all([post('/auth/register',body(m)),post('/auth/register',body(m),restarted)]);
      assert.deepEqual(results.map(r=>r.statusCode).sort(),[201,422]);
      const created=results.find(r=>r.statusCode===201)!,user=created.json().user_id;
      const row=(await pool.query('SELECT u.*,c.password_hash FROM bb_users u JOIN bb_password_credentials c ON c.user_id=u.id WHERE u.id=$1',[user])).rows[0];
      assert.equal(row.phone_e164,m.phone);assert.equal(row.username,'13800000006');assert.ok(row.phone_verified_at);assert.match(row.password_hash,/^\$argon2id\$/);
      assert.equal((await pool.query("SELECT count(*)::int n FROM bb_outbox WHERE event_type='user.registered'")).rows[0].n,1);
      assert.equal((await pool.query('SELECT count(*)::int n FROM bb_registration_events')).rows[0].n,1);
      assert.equal((await pool.query("SELECT count(*)::int n FROM bb_operations WHERE owner_user_id=$1 AND operation_kind='auth_register' AND status='submitted'",[user])).rows[0].n,1);
      assert.equal((await post('/auth/login',{username:'13800000006',password})).statusCode,200);
      assert.equal((await post('/auth/login',{username:m.phone,password})).json().user_id,user);
      const cookies=(created.headers['set-cookie'] as string[]).map(c=>c.split(';')[0]);
      const headers={origin,cookie:cookies.join('; '),'x-bb-csrf':cookies.find(c=>c.startsWith('bb_csrf='))!.slice(8)};
      const replacement='Synthetic-new-phone-password-2026';
      assert.equal((await app.inject({method:'POST',url:'/api/v1/account/password',headers,payload:{current_password:password,new_password:replacement}})).statusCode,200);
      assert.equal((await post('/auth/login',{username:m.phone,password:replacement})).statusCode,200);
      const closed=await app.inject({method:'POST',url:'/api/v1/account/closure',headers,payload:{password:replacement,confirm_username:'13800000006'}});
      assert.equal(closed.statusCode,200,closed.body);
      await pool.query("UPDATE bb_phone_registration_challenges SET issued_at=now()-interval '61 seconds' WHERE id=$1",[m.challengeId]);
      const repeat=await challenge('13800000006');
      assert.equal((await post('/auth/register',body(repeat))).statusCode,409);
      assert.equal((await pool.query('SELECT count(*)::int n FROM bb_registration_events')).rows[0].n,1);
    });
    await resetLimits();
    await t.test('source and global send budgets apply before transport',async()=>{
      await pool.query(`INSERT INTO bb_phone_registration_challenges(id,phone_e164,source_hash,code_mac,expires_at,state)
        SELECT 'source-'||i,'+8613900000000',$1,repeat('0',64),now()+interval '5 minutes','failed' FROM generate_series(1,20) i`,[digest('127.0.0.1')]);
      const before=delivered.size;
      assert.equal((await post('/auth/phone/challenges',{phone:'13800000007'})).statusCode,429);
      assert.equal(delivered.size,before);
      await resetLimits();
      // Synthetic reservations exercise limits without making any provider requests.
      await pool.query(`INSERT INTO bb_phone_registration_challenges(id,phone_e164,source_hash,code_mac,expires_at,state)
        SELECT 'rate-'||i,'+8613900000000',repeat('0',64),repeat('0',64),now()+interval '5 minutes','failed' FROM generate_series(1,500) i`);
      assert.equal((await post('/auth/phone/challenges',{phone:'13800000007'})).statusCode,429);
      assert.equal(delivered.size,before);
    });
  }finally{await app.close();await restarted.close();await pool.end();}
});
