import * as argon2 from 'argon2';
import type { FastifyInstance } from 'fastify';
import { PASSWORD_HELP, schemas } from '@bondbuddy/contracts';
import { Problem, transaction, uid } from './data.js';
import { checkPassword, clearCookies, json, origin, passwordOptions, passwordValid, session, type AuthConfig } from './auth.js';
import { recordOperation } from './observability.js';
import { completePhoneSignupReward } from './phone-signup-reward.js';
import { issuePhoneChallenge, consumePhoneChallenge } from './phone-challenges.js';
export { phoneCodeMac, issuePhoneChallenge } from './phone-challenges.js';
import { normalizePhone } from './phone-identity.js';

const invalid=()=>new Problem(422,'CHALLENGE_INVALID','Verification code is invalid or expired');
const passwordError=()=>new Problem(403,'PASSWORD_INVALID','Current password is incorrect');
const bound=()=>new Problem(409,'IDEMPOTENCY_CONFLICT','Phone is already bound; contact support for changes');
const masked=(phone:string)=>phone.slice(0,-8)+'****'+phone.slice(-4);
export function installPhoneVerification(app:FastifyInstance,config:AuthConfig){
 const db=config.pool;
 const ready=()=>{if(!config.phoneVerification)throw new Problem(503,'CAPABILITY_NOT_READY','Phone verification is not configured');return config.phoneVerification;};
 app.post('/api/v1/account/phone/challenges',{schema:{body:schemas.PhoneBindChallengeRequest,response:{201:schemas.PhoneCodeChallengeResponse}}},async(r,reply)=>{
  const p=await session(r,config,true);json(r);const transport=ready(),b=r.body as {phone:string;current_password:string},phone=normalizePhone(b.phone);
  const check=await transaction(db,async c=>{
   const user=(await c.query("SELECT username,phone_verified_at FROM bb_users WHERE id=$1 AND status='active' FOR UPDATE",[p.userId])).rows[0];
   if(!user?.username)return passwordError();
   if(await checkPassword(c,user.username,b.current_password,r.ip)!==p.userId)return passwordError();
   if(user.phone_verified_at)return bound();
   return null;
  });
  if(check)throw check;
  return reply.code(201).header('cache-control','no-store').send(await issuePhoneChallenge(db,transport,{phone,purpose:'bind_phone',userId:p.userId},r.ip));
 });
 app.post('/api/v1/account/phone',{schema:{body:schemas.PhoneBindRequest,response:{200:schemas.PhoneBindingResponse}}},async(r,reply)=>{
  const p=await session(r,config,true);json(r);const transport=ready(),b=r.body as {phone:string;challenge_id:string;code:string;current_password:string},phone=normalizePhone(b.phone);
  const result=await transaction(db,async c=>{
   const user=(await c.query("SELECT username,phone_e164,phone_verified_at FROM bb_users WHERE id=$1 AND status='active' FOR UPDATE",[p.userId])).rows[0];
   if(!user?.username||await checkPassword(c,user.username,b.current_password,r.ip)!==p.userId)return passwordError();
   if(user.phone_verified_at)return bound();
   const failure=await consumePhoneChallenge(c,transport,{phone,purpose:'bind_phone',userId:p.userId},b.challenge_id,b.code);if(failure)return failure;
   await c.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',['phone-bind:'+phone]);
   const other=await c.query('SELECT id FROM bb_users WHERE phone_e164=$1 AND id<>$2',[phone,p.userId]);if(other.rowCount)return bound();
   await c.query('UPDATE bb_users SET phone_e164=$2,phone_verified_at=now() WHERE id=$1',[p.userId,phone]);
   await completePhoneSignupReward(c,p.userId);
   await c.query("INSERT INTO bb_outbox(id,owner_user_id,aggregate_type,aggregate_id,event_type,payload) VALUES($1,$2,'user',$2,'user.phone_bound',$3)",[uid(),p.userId,{user_id:p.userId}]);
   await recordOperation(c,{owner:p.userId,requestId:r.id,traceId:r.id,kind:'auth_phone_bind',status:'submitted'});
   return {phone_masked:masked(phone),phone_verified:true as const};
  });
  if(result instanceof Problem)throw result;
  return reply.header('cache-control','no-store').send(result);
 });
 app.post('/api/v1/auth/phone/recovery/challenges',{schema:{body:schemas.PhoneRecoveryChallengeRequest,response:{201:schemas.PhoneCodeChallengeResponse}}},async(r,reply)=>{
  origin(r,config.allowedOrigin);json(r);const transport=ready(),b=r.body as {username:string;phone:string},phone=normalizePhone(b.phone);
  const user=await db.query("SELECT u.id FROM bb_users u JOIN bb_password_credentials c ON c.user_id=u.id WHERE u.username=$1 AND u.phone_e164=$2 AND u.phone_verified_at IS NOT NULL AND u.status='active'",[b.username.toLowerCase(),phone]);
  return reply.code(201).header('cache-control','no-store').send(await issuePhoneChallenge(db,transport,{phone,purpose:'password_reset',userId:user.rows[0]?.id??null},r.ip));
 });
 app.post('/api/v1/auth/phone/recovery/reset',{schema:{body:schemas.PhonePasswordResetRequest,response:{200:schemas.RecoveryResetResponse}}},async(r,reply)=>{
  origin(r,config.allowedOrigin);json(r);const transport=ready(),b=r.body as {username:string;phone:string;challenge_id:string;code:string;new_password:string},phone=normalizePhone(b.phone);
  if(!passwordValid(b.new_password))throw new Problem(422,'VALIDATION_FAILED',PASSWORD_HELP);
  const result=await transaction(db,async c=>{
   // Same owner-row-first lock order as login/binding/closure. A concurrent old-password
   // login cannot leave a valid session after this reset commits.
   const user=(await c.query("SELECT u.id FROM bb_users u JOIN bb_password_credentials p ON p.user_id=u.id WHERE u.username=$1 AND u.phone_e164=$2 AND u.phone_verified_at IS NOT NULL AND u.status='active' FOR UPDATE OF u",[b.username.toLowerCase(),phone])).rows[0];
   if(!user)return invalid();
   const failure=await consumePhoneChallenge(c,transport,{phone,purpose:'password_reset',userId:user.id},b.challenge_id,b.code);if(failure)return failure;
   await c.query('UPDATE bb_password_credentials SET password_hash=$2,updated_at=now() WHERE user_id=$1',[user.id,await argon2.hash(b.new_password,passwordOptions)]);
   const revoked=await c.query("UPDATE bb_auth_sessions SET revoked_at=now(),revoked_reason='password_changed' WHERE user_id=$1 AND revoked_at IS NULL",[user.id]);
   await c.query("UPDATE bb_phone_verification_challenges SET state='invalidated' WHERE user_id=$1 AND consumed_at IS NULL AND state IN ('sending','sent')",[user.id]);
   await c.query("UPDATE bb_recovery_tickets SET state='closed',token_hash=NULL WHERE user_id=$1 AND state IN ('open','issued')",[user.id]);
   await c.query("INSERT INTO bb_outbox(id,owner_user_id,aggregate_type,aggregate_id,event_type,payload) VALUES($1,$2,'user',$2,'user.password_changed',$3)",[uid(),user.id,{user_id:user.id,method:'verified_phone',revoked_sessions:revoked.rowCount??0}]);
   await recordOperation(c,{owner:user.id,requestId:r.id,traceId:r.id,kind:'auth_phone_password_reset',status:'submitted'});
   return {status:'password_reset' as const,sessions_revoked:revoked.rowCount??0};
  });
  if(result instanceof Problem)throw result;
  return reply.header('cache-control','no-store').header('set-cookie',clearCookies()).send(result);
 });
}
