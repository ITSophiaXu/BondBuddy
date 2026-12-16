import type { PoolClient } from 'pg';
import { SIGNUP_TRIAL_POINTS } from '@bondbuddy/contracts';
import { grantCredits } from './billing.js';

// Called inside the same transaction that verifies the unique phone identity.
export async function completePhoneSignupReward(c:PoolClient,userId:string){
 const event=await c.query('UPDATE bb_registration_events SET phone_reward_pending=false WHERE user_id=$1 AND phone_reward_pending RETURNING event_id',[userId]);
 if(!event.rows[0])return;
 await grantCredits(c,{owner:userId,source:'existing_grant',key:'signup-trial:'+userId,points:SIGNUP_TRIAL_POINTS,expiresAt:null,actor:'registration',reason:'one_time_signup_trial'});
 await c.query("INSERT INTO bb_outbox(id,owner_user_id,aggregate_type,aggregate_id,event_type,payload) VALUES($1,$2,'user',$2,'user.registered',$3)",[event.rows[0].event_id,userId,{user_id:userId,registration_event_id:event.rows[0].event_id,phone_verified:true}]);
}
