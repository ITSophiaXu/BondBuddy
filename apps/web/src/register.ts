import { ApiError } from './api.js';

// #7 registration form: client-side checks mirror RegisterRequest; the API remains the authority.
export const USERNAME_PATTERN = '[A-Za-z][A-Za-z0-9_]{2,31}';
export const USERNAME_HELP = '3–32 位，以字母开头，只能包含字母、数字和下划线，不区分大小写。';
export const PHONE_PATTERN = '(\\+86)?1[3-9][0-9]{9}';
export const validPhone = (value: string) => new RegExp(`^${PHONE_PATTERN}$`).test(value);
export const PASSWORD_HELP = '12–128 个字符。';
export type RegisterInput = { phone: string; code: string; challenge_id: string; password: string; confirm: string; agreed: boolean };

export function validateRegister(input: RegisterInput): string {
  if (!validPhone(input.phone)) return '请输入正确的中国大陆手机号。';
  if (!input.challenge_id) return '请先获取短信验证码。';
  if (!/^[0-9]{6}$/.test(input.code)) return '请输入 6 位短信验证码。';
  if (input.password.length < 12 || input.password.length > 128) return `密码长度不符合要求：${PASSWORD_HELP}`;
  if (input.password !== input.confirm) return '两次输入的密码不一致。';
  if (!input.agreed) return '请阅读并勾选同意用户协议后再注册。';
  return '';
}

export function registerErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError) || error.status === 0) return '网络连接中断，无法确认是否注册成功。请检查网络后重试；也可尝试使用手机号和密码登录。';
  if (error.status === 409) return '该手机号已有账号，请直接登录；已注销的账号请联系客服。';
  if (error.code === 'CHALLENGE_INVALID') return '验证码错误、过期或已使用，请重新获取验证码。';
  if (error.status === 422 && error.code === 'AGREEMENT_REQUIRED') return '用户协议已更新，请刷新页面，阅读新版本后重新勾选。';
  if (error.status === 422) return `填写内容不符合要求：请核对手机号、6 位验证码和密码。密码${PASSWORD_HELP}`;
  if (error.status === 429) return '尝试次数过多，请稍后再试。';
  if (error.code === 'CAPABILITY_NOT_READY') return '注册暂未开放，请稍后再试。';
  if (error.status === 503) return '短信或注册服务暂时不可用，请稍后重试。';
  if (error.code === 'CSRF_DENIED') return '页面验证未通过，请刷新页面后重试。';
  return '暂时无法完成注册，请稍后重试。';
}

/** Only a same-origin path or an https URL from the API becomes a link; anything else falls back to the policy page. */
export function agreementHref(value: string): string {
  if (value.startsWith('/') && !value.startsWith('//')) return value;
  try { return new URL(value).protocol === 'https:' ? value : '/#/data-policy'; } catch { return '/#/data-policy'; }
}
