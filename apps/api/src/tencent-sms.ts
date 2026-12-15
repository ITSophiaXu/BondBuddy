import { createHash, createHmac } from 'node:crypto';

export type RegistrationSms = { phone: string; code: string; challengeId: string };
export type SmsTransport = { send(input: RegistrationSms): Promise<void> };
export type PhoneRegistration = { transport: SmsTransport; codeSecret: string };
type TencentSmsConfig = { secretId: string; secretKey: string; sdkAppId: string; signName: string; templateId: string; region: string; token?: string; includeMinutes: boolean };
const sha = (value: string) => createHash('sha256').update(value).digest('hex');
const hmac = (key: string | Buffer, value: string) => createHmac('sha256', key).update(value).digest();

/** Tencent Cloud SMS 2021-01-11 / TC3; retries are deliberately left to a new, rate-limited challenge. */
export function tencentSms(config: TencentSmsConfig, http: typeof fetch = fetch): SmsTransport {
  return { async send({ phone, code, challengeId }) {
    const body = JSON.stringify({ PhoneNumberSet: [phone], SmsSdkAppId: config.sdkAppId, SignName: config.signName,
      TemplateId: config.templateId, TemplateParamSet: config.includeMinutes ? [code, '5'] : [code], SessionContext: challengeId });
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
    if (result.Response?.Error || statuses?.length !== 1 || statuses[0].Code !== 'Ok' || statuses[0].PhoneNumber !== phone)
      throw new Error('SMS provider did not accept the message');
  } };
}

/** No demo codes or production fallback. A separate server secret protects six-digit codes at rest. */
export function phoneRegistrationFromEnv(env: NodeJS.ProcessEnv = process.env): PhoneRegistration | undefined {
  if (env.BB_SMS_PROVIDER !== 'tencent') return undefined;
  const { BB_SMS_SECRET_ID: secretId, BB_SMS_SECRET_KEY: secretKey, BB_SMS_SDK_APP_ID: sdkAppId,
    BB_SMS_SIGN_NAME: signName, BB_SMS_TEMPLATE_ID: templateId, BB_SMS_CODE_SECRET: codeSecret } = env;
  if (!secretId || !secretKey || !sdkAppId || !signName || !templateId || !codeSecret || Buffer.byteLength(codeSecret) < 32) return undefined;
  if (!/^\d+$/.test(sdkAppId) || !/^\d+$/.test(templateId)) return undefined;
  return { codeSecret, transport: tencentSms({ secretId, secretKey, sdkAppId, signName, templateId,
    region: env.BB_SMS_REGION || 'ap-beijing', token: env.BB_SMS_TOKEN, includeMinutes: env.BB_SMS_TEMPLATE_INCLUDE_MINUTES === '1' }) };
}
