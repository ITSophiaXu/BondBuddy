import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createHash, createHmac } from 'node:crypto';
import { phoneVerificationFromEnv, tencentSms } from './tencent-sms.js';
import { normalizePhone } from './phone-identity.js';

const config = { secretId:'synthetic-id',secretKey:'synthetic-secret',sdkAppId:'1400000000',signName:'合成签名',templates:{bind_phone:'1234',password_reset:'5678'},region:'ap-beijing' };
const message = {phone:'+8613800000001',code:'123456',challengeId:'synthetic-challenge',purpose:'bind_phone' as const};
test('local and +86 input bind the same phone', () => {
  assert.equal(normalizePhone('13800000001'),message.phone);
  for(const raw of ['+113800000001','12800000001','138 0000 0001','138000000011'])assert.throws(()=>normalizePhone(raw));
});
test('Tencent adapter uses the documented TC3 signature, one recipient and exact template order', async () => {
  let calls=0;
  const http:typeof fetch=async (url,options)=>{
    calls++;
    assert.equal(url,'https://sms.tencentcloudapi.com/');
    const headers=options!.headers as Record<string,string>,body=String(options!.body);
    assert.equal(headers['X-TC-Action'],'SendSms');assert.equal(headers['X-TC-Version'],'2021-01-11');
    assert.equal(options!.redirect,'error');assert.ok(options!.signal);
    assert.deepEqual(JSON.parse(body),{PhoneNumberSet:[message.phone],SmsSdkAppId:config.sdkAppId,SignName:config.signName,TemplateId:config.templates.bind_phone,TemplateParamSet:[message.code],SessionContext:message.challengeId});
    // Independent verifier computes the authorization from captured bytes, not adapter internals.
    const sha=(x:string)=>createHash('sha256').update(x).digest('hex');
    const h=(k:string|Buffer,x:string)=>createHmac('sha256',k).update(x).digest();
    const date=new Date(Number(headers['X-TC-Timestamp'])*1000).toISOString().slice(0,10);
    const canonical=['POST','/','','content-type:application/json; charset=utf-8\nhost:sms.tencentcloudapi.com\n','content-type;host',sha(body)].join('\n');
    const scope=`${date}/sms/tc3_request`;
    const signature=h(h(h(h('TC3'+config.secretKey,date),'sms'),'tc3_request'),['TC3-HMAC-SHA256',headers['X-TC-Timestamp'],scope,sha(canonical)].join('\n')).toString('hex');
    assert.equal(headers.Authorization,`TC3-HMAC-SHA256 Credential=${config.secretId}/${scope}, SignedHeaders=content-type;host, Signature=${signature}`);
    return new Response(JSON.stringify({Response:{SendStatusSet:[{Code:'Ok',PhoneNumber:message.phone}]}}));
  };
  await tencentSms(config,http).send(message);assert.equal(calls,1);
});
test('provider rejection, malformed response and timeout never count as a successful send or retry', async () => {
  for(const response of [{Response:{Error:{Code:'AuthFailure'}}},{Response:{SendStatusSet:[{Code:'LimitExceeded',PhoneNumber:message.phone}]}},{Response:{}},{Response:{SendStatusSet:[{Code:'Ok',PhoneNumber:'+8613900000001'}]}}]) {
    let calls=0;
    await assert.rejects(tencentSms(config,async()=>{calls++;return new Response(JSON.stringify(response));}).send(message));
    assert.equal(calls,1);
  }
  await assert.rejects(tencentSms(config,async()=>{throw new Error('timeout');}).send(message));
});
test('missing configuration cannot enable paid SMS operations', () => {
  assert.equal(phoneVerificationFromEnv({}),undefined);
  assert.equal(phoneVerificationFromEnv({BB_SMS_PROVIDER:'tencent'}),undefined);
});
