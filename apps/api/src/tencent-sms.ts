import { createHash, createHmac } from 'node:crypto';
import type { PhoneCodePurpose } from '@bondbuddy/contracts';

export type VerificationSms = { phone: string; code: string; challengeId: string; purpose: PhoneCodePurpose };
export type SmsTransport = { send(input: VerificationSms): Promise<void> };
export type PhoneVerification = { transport: SmsTransport; codeSecret: string };
type TencentSmsConfig = { secretId: string; secretKey: string; sdkAppId: string; signName: string; templates:Record<PhoneCodePurpose,string>; region: string; token?: string };
const sha = (value: string) => createHash('sha256').update(value).digest('hex');
const hmac = (key: string | Buffer, value: string) => createHmac('sha256', key).update(value).digest();

/** Tencent Cloud SMS 2021-01-11 / TC3; retries are deliberately left to a new, rate-limited challenge. */
export function tencentSms(config: TencentSmsConfig, http: typeof fetch = fetch): SmsTransport {
  return { async send({ phone, code, challengeId, purpose }) {
    const body = JSON.stringify({ PhoneNumberSet: [phone], SmsSdkAppId: config.sdkAppId, SignName: config.signName,
      TemplateId: config.templates[purpose], TemplateParamSet: [code], SessionContext: challengeId });
    const timestamp = Math.floor(Date.now() / 1000), date = new Date(timestamp * 1000).toISOString().slice(0, 10);
    const host = 'sms.tencentcloudapi.com', contentType = 'application/json; charset=utf-8';
    const signedHeaders = 'content-type;host';
    const canonical = `POST\n/\n\ncontent-type:${contentType}\nhost:${host}\n\n${signedHeaders}\n${sha(body)}`;
    const scope = `${date}/sms/tc3_request`;
    const signingKey = hmac(hmac(hmac(`TC3${config.secretKey}`, date), 'sms'), 'tc3_request');
    const signature = hmac(signingKey, `TC3-HMAC-SHA256\n${timestamp}\n${scope}\n${sha(canonical)}`).toString('hex');
    const headers: Record<string, string> = { 'Content-Type': contentType, Host: host,
      Authorization: `TC3-HMAC-SHA256 Credential=${config.secretId}/${scope}, SignedHeaders=${signedHeaders}, Signature=${signature}`,
      'X-TC-Action': 'SendSms', 'X-TC-Version': '2021-01-11', 'X-TC-Region': config.region, 'X-TC-Timestamp': String(timestamp) };
    if (config.token) headers['X-TC-Token'] = config.token;
    const response = await http(`https://${host}/`, { method: 'POST', headers, body, signal: AbortSignal.timeout(10_000), redirect: 'error' });
    if (!response.ok) throw new Error('SMS provider request failed');
    const result = await response.json() as { Response?: { Error?: unknown; SendStatusSet?: Array<{ Code?: string; PhoneNumber?: string }> } };
    const statuses = result.Response?.SendStatusSet;
    if (result.Response?.Error || statuses?.length !== 1 || statuses[0].Code !== 'Ok' || statuses[0].PhoneNumber !== phone) {
      const raw=(result.Response?.Error as {Code?:unknown}|undefined)?.Code??statuses?.[0]?.Code;
      const error=new Error('SMS provider did not accept the message') as Error&{providerCode:string};
      error.providerCode=typeof raw==='string'&&/^[A-Za-z0-9_.-]{1,128}$/.test(raw)?raw:'INVALID_PROVIDER_RESPONSE';throw error;
    }
  } };
}

/** No demo codes or production fallback. A separate server secret protects six-digit codes at rest. */
export function phoneVerificationFromEnv(env: NodeJS.ProcessEnv = process.env): PhoneVerification | undefined {
  if (env.BB_SMS_VERIFICATION_ENABLED !== '1') return undefined;
  const invalid = () => { throw new Error('Enabled phone verification requires complete Tencent SMS configuration'); };
  if (env.BB_SMS_PROVIDER !== 'tencent') return invalid();
  const { BB_SMS_SECRET_ID: secretId, BB_SMS_SECRET_KEY: secretKey, BB_SMS_SDK_APP_ID: sdkAppId,
    BB_SMS_SIGN_NAME: signName, BB_SMS_BIND_TEMPLATE_ID: bindTemplate, BB_SMS_RESET_TEMPLATE_ID: resetTemplate, BB_SMS_CODE_SECRET: codeSecret } = env;
  if (!secretId || !secretKey || !sdkAppId || !signName || !bindTemplate || !resetTemplate || !codeSecret || Buffer.byteLength(codeSecret) < 32) return invalid();
  if (![sdkAppId,bindTemplate,resetTemplate].every(v=>/^\d+$/.test(v))) return invalid();
  return { codeSecret, transport: tencentSms({ secretId, secretKey, sdkAppId, signName, templates:{bind_phone:bindTemplate,register_phone:bindTemplate,password_reset:resetTemplate},
    region: env.BB_SMS_REGION || 'ap-beijing', token: env.BB_SMS_TOKEN }) };
}
