import { createHmac, randomInt, timingSafeEqual } from 'node:crypto';
import type { Pool, PoolClient } from 'pg';
import { PHONE_CODE_RULES, PHONE_CODE_DAILY_LIMIT, type PhoneCodePurpose } from '@bondbuddy/contracts';
import { digest, Problem, transaction, uid } from './data.js';
import type { PhoneVerification } from './tencent-sms.js';

const invalid=()=>new Problem(422,'CHALLENGE_INVALID','Verification code is invalid or expired');
type Scope={phone:string;purpose:PhoneCodePurpose;userId:string|null;registrationName?:string};
export const phoneCodeMac=(secret:string,id:string,scope:Scope,code:string)=>
 createHmac('sha256',secret).update(JSON.stringify([id,scope.phone,scope.purpose,scope.userId,...(scope.purpose==='register_phone'?[scope.registrationName]:[]),code])).digest('hex');

export async function issuePhoneChallenge(pool:Pool,config:PhoneVerification,scope:Scope,ip:string){
 const id=uid(),code=String(randomInt(0,1_000_000)).padStart(6,'0'),source=digest(ip);
 const expires=new Date(Date.now()+PHONE_CODE_RULES.ttlSeconds*1000);
 await transaction(pool,async c=>{
  await c.query("SELECT pg_advisory_xact_lock(hashtextextended('phone-verification-send',0))");
  await c.query("DELETE FROM bb_phone_verification_challenges WHERE issued_at<now()-interval '30 days'");
  const q=await c.query("SELECT count(*) FILTER(WHERE phone_e164=$1 AND issued_at>now()-interval '60 seconds')::int AS cooldown,count(*) FILTER(WHERE phone_e164=$1 AND issued_at>now()-interval '1 hour')::int AS phone_hour,count(*) FILTER(WHERE phone_e164=$1)::int AS phone_day,count(*) FILTER(WHERE source_hash=$2 AND issued_at>now()-interval '1 hour')::int AS source_hour,count(*) FILTER(WHERE source_hash=$2)::int AS source_day,count(*) FILTER(WHERE (user_id=$3 OR ($4::text IS NOT NULL AND registration_username=$4)) AND issued_at>now()-interval '1 hour')::int AS owner_hour,count(*)::int AS total FROM bb_phone_verification_challenges WHERE issued_at>now()-interval '24 hours'",[scope.phone,source,scope.userId,scope.registrationName??null]);
  const n=q.rows[0];
  if(n.cooldown||n.phone_hour>=5||n.phone_day>=10||n.source_hour>=20||n.source_day>=50||n.owner_hour>=5||n.total>=500)
   throw new Problem(429,'RATE_LIMITED','Please wait before requesting another verification code');
  await c.query("UPDATE bb_phone_verification_challenges SET state='invalidated' WHERE phone_e164=$1 AND purpose=$2 AND user_id IS NOT DISTINCT FROM $3 AND registration_username IS NOT DISTINCT FROM $4 AND state IN ('sending','sent') AND consumed_at IS NULL",[scope.phone,scope.purpose,scope.userId,scope.registrationName??null]);
  await c.query("INSERT INTO bb_phone_verification_challenges(id,phone_e164,purpose,user_id,source_hash,code_mac,expires_at,state,registration_username) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)",
   [id,scope.phone,scope.purpose,scope.userId,source,phoneCodeMac(config.codeSecret,id,scope,code),expires,scope.userId||scope.purpose==='register_phone'?'sending':'unavailable',scope.registrationName??null]);
 });
 // Unknown accounts get the same response and limits, without transmitting an SMS.
 if(scope.userId||scope.purpose==='register_phone'){
  try{
   await config.transport.send({phone:scope.phone,purpose:scope.purpose,code,challengeId:id});
   await pool.query("UPDATE bb_phone_verification_challenges SET state='sent' WHERE id=$1 AND state='sending'",[id]);
  }catch(error){
   await pool.query("UPDATE bb_phone_verification_challenges SET state='failed',provider_error_code=$2 WHERE id=$1 AND state='sending'",[id,error instanceof Error&&'providerCode' in error&&typeof error.providerCode==='string'?error.providerCode.slice(0,128):'TRANSPORT_ERROR']);
   // Public recovery keeps its generic response even if the provider is down;
   // a different error for existing accounts would disclose account/phone matches.
   if(scope.purpose!=='password_reset'){
    if(error instanceof Error&&'providerCode' in error&&error.providerCode==='LimitExceeded.PhoneNumberDailyLimit')
     throw new Problem(429,PHONE_CODE_DAILY_LIMIT,'Daily verification SMS limit reached; try again tomorrow');
    throw new Problem(503,'DATA_UNAVAILABLE','Verification SMS could not be sent; try again later');
   }
  }
 }
 return {challenge_id:id,expires_at:expires.toISOString(),retry_after_seconds:60 as const};
}

// Failures are returned so attempts and successful consumption commit with the caller.
export async function consumePhoneChallenge(c:PoolClient,config:PhoneVerification,scope:Scope,id:string,code:string){
 const q=await c.query('SELECT *,expires_at>now() AS unexpired FROM bb_phone_verification_challenges WHERE id=$1 FOR UPDATE',[id]),r=q.rows[0];
 if(!r||r.phone_e164!==scope.phone||r.purpose!==scope.purpose||r.user_id!==scope.userId||(r.registration_username??null)!==(scope.registrationName??null)||r.state!=='sent'||!r.unexpired||r.consumed_at||r.attempts>=PHONE_CODE_RULES.maxAttempts)return invalid();
 const mac=phoneCodeMac(config.codeSecret,id,scope,code);
 if(!timingSafeEqual(Buffer.from(r.code_mac,'hex'),Buffer.from(mac,'hex'))){
  await c.query("UPDATE bb_phone_verification_challenges SET attempts=attempts+1,state=CASE WHEN attempts>=4 THEN 'invalidated' ELSE state END WHERE id=$1",[id]);return invalid();
 }
 await c.query('UPDATE bb_phone_verification_challenges SET consumed_at=now() WHERE id=$1',[id]);return null;
}
