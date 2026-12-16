import assert from 'node:assert/strict';
import test from 'node:test';
import {Pool} from 'pg';
import type {VerificationSms} from './tencent-sms.js';
import {SIGNUP_TRIAL_POINTS,BILLING_WIRE_HEADER,BILLING_WIRE_VERSION} from '@bondbuddy/contracts';
import {createServer} from './server.js';
import {isolatedTestDatabase} from './test-database.js';
import {auditCredits} from './billing-audit.js';
import {creditBalance} from './billing.js';
import {type PaymentProvider,type VerifiedPayment} from './payments.js';

const database=await isolatedTestDatabase(undefined,'signup-trial-topup');
test('signup trial and exact topups replace new subscription sales without reissuing credits',{skip:!database,timeout:120000},async t=>{
 const pool=new Pool({connectionString:database}),origin='http://signup.test',receipts=new Map<string,VerifiedPayment>();let checkoutCalls=0;const inbox=new Map<string,VerificationSms>();
 const provider:PaymentProvider={name:'wechat',merchantId:'synthetic-trial-topup',acknowledgement:{code:'SUCCESS'},
  create:async o=>{checkoutCalls++;receipts.set(o.id,{orderId:o.id,merchantId:o.merchant_id,amountFen:o.amount_fen,currency:'CNY',state:'pending',transactionId:null});return{checkoutUrl:'weixin://wxpay/bizpayurl?pr=synthetic-trial-topup'};},
  query:async o=>receipts.get(o.id)!,verifyCallback:async(_headers,body)=>JSON.parse(body)};
 const app=createServer({pool,allowedOrigin:origin,auth:{termsVersion:'synthetic-trial-v1',phoneVerification:{codeSecret:'synthetic-signup-trial-phone-secret-32-bytes',transport:{async send(m:VerificationSms){inbox.set(m.challengeId,m);}}}},enablePaidAuthoring:true,enableSubscriptionBilling:true,paymentProviders:[provider]});
 const jar=(res:any)=>Object.fromEntries((res.headers['set-cookie'] as string[]).map(s=>s.split(';')[0].split('=')));
 let cookies:Record<string,string>={},owner='';
 const send=(method:string,url:string,payload?:any)=>app.inject({method:method as any,url,headers:{origin,cookie:Object.entries(cookies).map(([k,v])=>k+'='+v).join('; '),...(cookies.bb_csrf?{'x-bb-csrf':cookies.bb_csrf}:{}),[BILLING_WIRE_HEADER]:BILLING_WIRE_VERSION},payload});
 const registration={username:'synthetic_trial_new',password:'Synthetic trial password 123!',phone:'13800000009',accepted_terms_version:'synthetic-trial-v1'};
 try{
  await t.test('registration grants nothing; binding grants once; login and duplicate registration never reissue',async()=>{
   const first=await send('POST','/api/v1/auth/register',registration);assert.equal(first.statusCode,201,first.body);cookies=jar(first);owner=first.json().user_id;
   assert.deepEqual(await creditBalance(pool,owner),{available:0,frozen:0});
   const challenge=await send('POST','/api/v1/account/phone/challenges',{phone:'13800000101',current_password:registration.password});assert.equal(challenge.statusCode,201,challenge.body);
   const sms=inbox.get(challenge.json().challenge_id)!;const binding={phone:sms.phone,challenge_id:sms.challengeId,code:sms.code,current_password:registration.password};
   assert.equal((await send('POST','/api/v1/account/phone',binding)).statusCode,200);assert.equal((await send('POST','/api/v1/account/phone',binding)).statusCode,409);
   assert.deepEqual(await creditBalance(pool,owner),{available:SIGNUP_TRIAL_POINTS,frozen:0});
   const lot=(await pool.query('SELECT source,source_key,original_points::text,expires_at,cash_order_id FROM bb_credit_lots WHERE owner_user_id=$1',[owner])).rows;
   assert.equal(lot.length,1);assert.equal(lot[0].source,'existing_grant');assert.equal(lot[0].source_key,'signup-trial:'+owner);assert.equal(lot[0].expires_at,null);assert.equal(lot[0].cash_order_id,null);
   const second=await send('POST','/api/v1/auth/register',registration);assert.equal(second.statusCode,409);
   const login=await send('POST','/api/v1/auth/login',{username:registration.username,password:registration.password});assert.equal(login.statusCode,200,login.body);cookies=jar(login);
   assert.deepEqual(await creditBalance(pool,owner),{available:SIGNUP_TRIAL_POINTS,frozen:0});assert.equal((await auditCredits(pool,owner)).consistent,true);
   const count=(await pool.query("SELECT count(*)::int n FROM bb_credit_events WHERE owner_user_id=$1 AND reason='one_time_signup_trial'",[owner])).rows[0].n;assert.equal(count,1);
  });
  await t.test('grant failure rolls back binding, challenge consumption and pending reward together',async()=>{
   await pool.query(`CREATE FUNCTION synthetic_reject_signup_grant() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.source_key LIKE 'signup-trial:%' THEN RAISE EXCEPTION 'synthetic grant failure'; END IF; RETURN NEW; END $$`);
   await pool.query('CREATE TRIGGER synthetic_reject_signup_grant BEFORE INSERT ON bb_credit_lots FOR EACH ROW EXECUTE FUNCTION synthetic_reject_signup_grant()');
   try{const registered=await send('POST','/api/v1/auth/register',{...registration,username:'synthetic_trial_rollback'});assert.equal(registered.statusCode,201,registered.body);const saved=cookies;cookies=jar(registered);try{const challenge=await send('POST','/api/v1/account/phone/challenges',{phone:'13800000102',current_password:registration.password});assert.equal(challenge.statusCode,201,challenge.body);const sms=inbox.get(challenge.json().challenge_id)!;const failed=await send('POST','/api/v1/account/phone',{phone:sms.phone,challenge_id:sms.challengeId,code:sms.code,current_password:registration.password});assert.equal(failed.statusCode,500,failed.body);assert.equal(failed.json().code,'DATA_UNAVAILABLE');const id=registered.json().user_id;assert.deepEqual(await creditBalance(pool,id),{available:0,frozen:0});assert.equal((await pool.query('SELECT phone_verified_at FROM bb_users WHERE id=$1',[id])).rows[0].phone_verified_at,null);assert.equal((await pool.query('SELECT consumed_at FROM bb_phone_verification_challenges WHERE id=$1',[sms.challengeId])).rows[0].consumed_at,null);assert.equal((await pool.query('SELECT phone_reward_pending FROM bb_registration_events WHERE user_id=$1',[id])).rows[0].phone_reward_pending,true);}finally{cookies=saved;}}finally{await pool.query('DROP TRIGGER synthetic_reject_signup_grant ON bb_credit_lots');await pool.query('DROP FUNCTION synthetic_reject_signup_grant()');}
  });
  await t.test('new subscriptions, renewals, upgrades and old bonus packs cannot open a checkout',async()=>{
   const catalog=(await send('GET','/api/v1/subscriptions/catalog')).json();assert.deepEqual(catalog.plans,[]);assert.equal(catalog.auto_renew_available,false);
   for(const url of ['/api/v1/subscriptions','/api/v1/subscriptions/synthetic-old/renew']){
    const r=await send('POST',url,{request_id:crypto.randomUUID(),plan_id:'light',provider:'wechat'});assert.equal(r.statusCode,503,r.body);
   }
   const upgrade=await send('POST','/api/v1/subscriptions/change-quotes',{request_id:crypto.randomUUID(),plan_id:'professional',billing_cycle:'monthly'});assert.equal(upgrade.statusCode,503,upgrade.body);
   const auto=await send('POST','/api/v1/subscriptions/synthetic-old/auto-renew',{request_id:crypto.randomUUID(),enabled:true});assert.equal(auto.statusCode,503,auto.body);
   const packs=(await send('GET','/api/v1/credits/recharge-config')).json();assert.equal(packs.enabled,false);assert.deepEqual(packs.packs,[]);
   const legacy=await send('POST','/api/v1/credits/recharge-orders',{request_id:crypto.randomUUID(),pack_id:'cny500',provider:'wechat'});assert.equal(legacy.statusCode,503,legacy.body);
   assert.equal(checkoutCalls,0);assert.equal((await pool.query('SELECT count(*)::int n FROM bb_recharge_orders')).rows[0].n,0);
  });
  await t.test('exact topup grants paid points once and leaves free points cashless',async()=>{
   const body={request_id:crypto.randomUUID(),amount_fen:'12345',provider:'wechat'};
   const a=await send('POST','/api/v1/commerce/topups',body);assert.equal(a.statusCode,201,a.body);const order=a.json();assert.equal(String(order.points),'12345');assert.equal(checkoutCalls,1);
   assert.equal((await send('POST','/api/v1/commerce/topups',body)).json().order_id,order.order_id);assert.equal(checkoutCalls,1);
   const receipt:VerifiedPayment={...receipts.get(order.order_id)!,state:'paid',transactionId:'synthetic-'+order.order_id,payerCash:{amountFen:12345,currency:'CNY'}};receipts.set(order.order_id,receipt);
   const refresh=await send('POST','/api/v1/commerce/topups/'+order.order_id+'/refresh',{});assert.equal(refresh.statusCode,200,refresh.body);assert.equal(refresh.json().state,'paid');
   await send('POST','/api/v1/commerce/topups/'+order.order_id+'/refresh',{});
   const callback=await app.inject({method:'POST',url:'/api/v1/payments/wechat/callback',payload:receipt});assert.equal(callback.statusCode,200,callback.body);
   assert.deepEqual(await creditBalance(pool,owner),{available:SIGNUP_TRIAL_POINTS+12345,frozen:0});
   const lots=(await pool.query('SELECT source,original_points::text,expires_at,cash_order_id FROM bb_credit_lots WHERE owner_user_id=$1 ORDER BY source',[owner])).rows;assert.equal(lots.length,2);assert.equal(lots.find(x=>x.source==='purchase').expires_at,null);assert.equal(lots.find(x=>x.source==='existing_grant').cash_order_id,null);
   assert.equal((await auditCredits(pool,owner)).consistent,true);
  });
 }finally{await app.close();await pool.end();}
});
