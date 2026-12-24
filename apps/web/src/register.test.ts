import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from './api.js';
import { PHONE_CODE_DAILY_LIMIT } from '@bondbuddy/contracts';
import { agreementHref, registerErrorMessage, validateRegister, validatePhoneChallenge, phoneChallengeErrorMessage } from './register.js';

const valid = { username: 'Synthetic_user1', phone:'13800000001', password: 'Synthetic-password-1', confirm: 'Synthetic-password-1', agreed: true };

test('register form checks mirror the RegisterRequest contract', () => {
  assert.equal(validateRegister(valid), '');
  for(const phone of ['', '12800000001','abc','138 0000 0001'])assert.match(validateRegister({...valid,phone}),/手机号/);
  assert.equal(validateRegister({...valid,phone:'+8613800000001'}),'');
  for (const username of ['ab', '1abc', 'a-b-c', 'a'.repeat(33), '用户名abc']) assert.match(validateRegister({ ...valid, username }), /用户名格式/);
  assert.equal(validateRegister({ ...valid, username: 'a'.repeat(32) }), '');
  assert.match(validateRegister({ ...valid, password: 'short', confirm: 'short' }), /8–32/);
  const long = 'x'.repeat(32)+'1';
  assert.match(validateRegister({ ...valid, password: long, confirm: long }), /8–32/);
  assert.match(validateRegister({ ...valid, confirm: 'Synthetic-password-2' }), /不一致/);
  assert.match(validateRegister({ ...valid, agreed: false }), /勾选/);
});

test('register errors are friendly and only 409 says the username is taken', () => {
  assert.match(registerErrorMessage(new ApiError(409, 'IDEMPOTENCY_CONFLICT')), /已被使用/);
  assert.match(registerErrorMessage(new ApiError(422, 'AGREEMENT_REQUIRED')), /协议已更新/);
  assert.match(registerErrorMessage(new ApiError(422, 'VALIDATION_FAILED')), /不符合要求/);
  assert.match(registerErrorMessage(new ApiError(429, 'RATE_LIMITED')), /稍后再试/);
  assert.match(registerErrorMessage(new ApiError(503, 'CAPABILITY_NOT_READY')), /暂未开放/);
  assert.match(registerErrorMessage(new TypeError('Failed to fetch')), /网络连接中断/);
  for (const error of [new ApiError(422, 'VALIDATION_FAILED'), new ApiError(429, 'RATE_LIMITED'), new ApiError(500, 'DATA_UNAVAILABLE'), new TypeError('x')])
    assert.doesNotMatch(registerErrorMessage(error), /用户名或手机号已被使用/);
});

test('agreement link accepts same-origin paths and https only', () => {
  assert.equal(agreementHref('/#/data-policy'), '/#/data-policy');
  assert.equal(agreementHref('https://example.invalid/terms'), 'https://example.invalid/terms');
  for (const bad of ['javascript:alert(1)', '//evil.example/x', 'http://example.invalid/terms', 'nonsense']) assert.equal(agreementHref(bad), '/#/data-policy');
});


test('register rejects missing character classes and accepts the 8-character minimum', () => {
  for (const password of ['12345678', 'abcdefgh', 'Abc1234\n']) {
    assert.match(validateRegister({...valid, password, confirm:password}), /至少包含英文字母和数字/);
  }
  for (const password of ['Abc12345', 'Abc12!@#']) {
    assert.equal(validateRegister({...valid, password, confirm:password}), '');
  }
});


test('requesting an SMS validates contact and consent even with empty or invalid passwords',()=>{
 for(const fields of [{password:'',confirm:''},{password:'short',confirm:'different'},{password:'12345678',confirm:''}]){
  const input={...valid,...fields};assert.equal(validatePhoneChallenge(input),'');assert.match(validateRegister(input),/密码/);
 }
 assert.match(validatePhoneChallenge({...valid,username:'ab'}),/用户名/);
 assert.match(validatePhoneChallenge({...valid,phone:'12800000001'}),/手机号/);
 assert.match(validatePhoneChallenge({...valid,agreed:false}),/协议/);
});
test('SMS request errors describe sending and contact fields rather than registration or passwords',()=>{
 assert.doesNotMatch(phoneChallengeErrorMessage(new TypeError('network')),/注册成功/);
 assert.doesNotMatch(phoneChallengeErrorMessage(new ApiError(422,'VALIDATION_FAILED')),/密码/);
 assert.match(phoneChallengeErrorMessage(new ApiError(422,'AGREEMENT_REQUIRED')),/协议已更新/);
 assert.match(phoneChallengeErrorMessage(new ApiError(503,'DATA_UNAVAILABLE')),/发送失败/);
});

test('daily SMS quota exhaustion tells users to retry tomorrow instead of reporting an outage',()=>{
 const error=new ApiError(429,PHONE_CODE_DAILY_LIMIT);
 assert.match(phoneChallengeErrorMessage(error),/今日.*上限.*明天/);
 assert.equal(registerErrorMessage(error),phoneChallengeErrorMessage(error));
 assert.doesNotMatch(phoneChallengeErrorMessage(error),/发送失败|暂时不可用/);
 assert.doesNotMatch(phoneChallengeErrorMessage(new ApiError(429,'RATE_LIMITED')),/明天/);
});
