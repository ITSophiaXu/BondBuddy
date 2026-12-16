import { Type, type TSchema } from '@sinclair/typebox';
import { NewPasswordSchema } from './password-policy.js';
const obj=<T extends Record<string,TSchema>>(properties:T)=>Type.Object(properties,{additionalProperties:false});
export const PHONE_NUMBER_PATTERN='^(\\+86)?1[3-9][0-9]{9}$';
export const PHONE_CODE_PURPOSES=['bind_phone','password_reset','register_phone'] as const;
export type PhoneCodePurpose=typeof PHONE_CODE_PURPOSES[number];
export const PHONE_CODE_RULES={ttlSeconds:300,retrySeconds:60,maxAttempts:5} as const;
export const PHONE_CODE_DAILY_LIMIT='PHONE_CODE_DAILY_LIMIT' as const;
const phone=Type.String({pattern:PHONE_NUMBER_PATTERN});
const username=Type.String({pattern:'^[A-Za-z][A-Za-z0-9_]{2,31}$'});
const challenge_id=Type.String({minLength:1,maxLength:128,pattern:'^[A-Za-z0-9_-]+$'});
const code=Type.String({pattern:'^[0-9]{6}$'});
const current_password=Type.String({minLength:1,maxLength:512});
export const phoneVerificationSchemas={
 PhoneRegistrationChallengeRequest:obj({username,phone,accepted_terms_version:Type.String({minLength:1})}),
 PhoneBindChallengeRequest:obj({phone,current_password}),
 PhoneCodeChallengeResponse:obj({challenge_id,expires_at:Type.String({pattern:'^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?Z$'}),retry_after_seconds:Type.Literal(60)}),
 PhoneBindRequest:obj({phone,challenge_id,code,current_password}),
 PhoneBindingResponse:obj({phone_masked:Type.String(),phone_verified:Type.Literal(true)}),
 PhoneRecoveryChallengeRequest:obj({username,phone}),
 PhonePasswordResetRequest:obj({username,phone,challenge_id,code,new_password:NewPasswordSchema})
};
