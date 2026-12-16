import assert from 'node:assert/strict';
import {test} from 'node:test';
import {Pool} from 'pg';
import {createServer} from './server.js';
import {isolatedTestDatabase} from './test-database.js';
import {creditBalance} from './billing.js';
const connection=await isolatedTestDatabase(undefined,'registration-phone-required');
test('registration requires a phone but never treats an unverified submission as verified identity',{skip:!connection},async()=>{
 const pool=new Pool({connectionString:connection}),origin='http://registration.test';
 const app=createServer({pool,allowedOrigin:origin,auth:{termsVersion:'synthetic-v1',phoneVerification:null}});
 const payload={username:'new_phone_user',phone:'19900000001',password:'Synthetic123',accepted_terms_version:'synthetic-v1'};
 const post=(path:string,body:unknown,headers:any={origin})=>app.inject({method:'POST',url:'/api/v1'+path,headers,payload:body as any});
 try{
  const {phone,...missing}=payload;
  for(const body of [missing,{...payload,phone:''},{...payload,phone:'12800000001'},{...payload,phone:'199 0000 0001'}])assert.equal((await post('/auth/register',body)).statusCode,422);
  assert.equal((await pool.query('SELECT count(*)::int n FROM bb_users WHERE username=$1',[payload.username])).rows[0].n,0);
  const registered=await post('/auth/register',payload);assert.equal(registered.statusCode,201,registered.body);const id=registered.json().user_id;
  const cs=(registered.headers['set-cookie'] as string[]).map(x=>x.split(';')[0]),headers={origin,cookie:cs.join('; '),'x-bb-csrf':cs.find(x=>x.startsWith('bb_csrf='))!.slice(8)};
  const stored=(await pool.query('SELECT registration_phone_e164,phone_e164,phone_verified_at FROM bb_users WHERE id=$1',[id])).rows[0];assert.deepEqual(stored,{registration_phone_e164:'+8619900000001',phone_e164:null,phone_verified_at:null});
  const profile=(await app.inject({url:'/api/v1/account',headers})).json();assert.equal(profile.registration_phone_masked,'+86199****0001');assert.equal(profile.phone_masked,null);assert.equal(profile.phone_verified,false);assert.equal(profile.phone_verification_available,false);assert.equal(profile.self_service_recovery,'unavailable');assert.equal(JSON.stringify(profile).includes(phone),false);
  assert.deepEqual(await creditBalance(pool,id),{available:0,frozen:0});assert.equal((await post('/auth/login',{username:payload.username,password:payload.password})).statusCode,200);
  assert.equal((await post('/account/phone/challenges',{phone,current_password:payload.password},headers)).statusCode,503);
  assert.equal((await post('/auth/phone/recovery/challenges',{username:payload.username,phone})).statusCode,503);
  assert.equal((await app.inject('/api/v1/auth/agreement')).json().phone_verification_available,false);
  assert.equal((await pool.query('SELECT count(*)::int n FROM bb_phone_verification_challenges')).rows[0].n,0);
  assert.equal((await post('/auth/register',{...payload,username:'other_pending_user',phone:'+8619900000001'})).statusCode,201,'unverified submissions cannot squat verified phone identity');
  assert.equal((await pool.query('SELECT count(*)::int n FROM bb_credit_lots')).rows[0].n,0);
  assert.equal((await post('/auth/register',payload)).statusCode,409);
 }finally{await app.close();await pool.end();}
});
