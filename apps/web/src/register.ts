import { ApiError } from './api.js';
import { PASSWORD_HELP, PHONE_NUMBER_PATTERN, PHONE_CODE_DAILY_LIMIT, passwordValid } from '@bondbuddy/contracts';
export { PASSWORD_HELP } from '@bondbuddy/contracts';

// #7 registration form: client-side checks mirror RegisterRequest; the API remains the authority.
export const USERNAME_PATTERN = '[A-Za-z][A-Za-z0-9_]{2,31}';
export const USERNAME_HELP = '3–32 位，以字母开头，只能包含字母、数字和下划线，不区分大小写。';
export const PHONE_DAILY_LIMIT_MESSAGE = '该手机号今日验证码发送次数已达上限，请明天再试。';
export type RegisterInput = { username: string; phone: string; password: string; confirm: string; agreed: boolean };

function validateRegistrationContact(input:Pick<RegisterInput,'username'|'phone'>):string{
  if (!new RegExp(`^${USERNAME_PATTERN}$`).test(input.username)) return `用户名格式不正确：${USERNAME_HELP}`;
  if (!new RegExp(PHONE_NUMBER_PATTERN).test(input.phone)) return '请输入正确的中国大陆手机号。';
  return '';
}

/** Requesting a code does not depend on either password field or on the code itself. */
export function validatePhoneChallenge(input:Pick<RegisterInput,'username'|'phone'|'agreed'>):string{
  return validateRegistrationContact(input)||(!input.agreed?'请先阅读并勾选同意用户协议后获取验证码。':'');
}

export function validateRegister(input: RegisterInput): string {
  const invalid=validateRegistrationContact(input);if(invalid)return invalid;
  if (!passwordValid(input.password)) return `密码不符合要求：${PASSWORD_HELP}`;
  if (input.password !== input.confirm) return '两次输入的密码不一致。';
  if (!input.agreed) return '请阅读并勾选同意用户协议后再注册。';
  return '';
}

export function phoneChallengeErrorMessage(error:unknown):string{
  if(!(error instanceof ApiError)||error.status===0)return '网络连接中断，无法确认验证码是否发送，请稍后重试。';
  if(error.status===422&&error.code!=='AGREEMENT_REQUIRED')return '请检查用户名和手机号是否填写正确。';
  return registerErrorMessage(error);
}

export function registerErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError) || error.status === 0) return '网络连接中断，无法确认是否注册成功。请检查网络后重试；如提示用户名已被使用，请直接登录。';
  if(error.code===PHONE_CODE_DAILY_LIMIT)return PHONE_DAILY_LIMIT_MESSAGE;
  if(error.code==='CHALLENGE_INVALID')return '验证码错误、过期或已使用，请核对后重试，必要时重新获取。';
  if (error.status === 409) return '用户名或手机号已被使用，请更换；已有账号请直接登录。';
  if (error.status === 422 && error.code === 'AGREEMENT_REQUIRED') return '用户协议已更新，请刷新页面，阅读新版本后重新勾选。';
  if (error.status === 422) return `填写内容不符合要求：用户名${USERNAME_HELP}密码${PASSWORD_HELP}`;
  if (error.status === 429) return '尝试次数过多，请稍后再试。';
  if(error.status===503&&error.code==='DATA_UNAVAILABLE')return '验证码暂时发送失败，请稍后重试。';
  if (error.code === 'CAPABILITY_NOT_READY') return '注册暂未开放，请稍后再试。';
  if (error.code === 'CSRF_DENIED') return '页面验证未通过，请刷新页面后重试。';
  return '暂时无法完成注册，请稍后重试。';
}

/** Only a same-origin path or an https URL from the API becomes a link; anything else falls back to the policy page. */
export function agreementHref(value: string): string {
  if (value.startsWith('/') && !value.startsWith('//')) return value;
  try { return new URL(value).protocol === 'https:' ? value : '/#/data-policy'; } catch { return '/#/data-policy'; }
}
