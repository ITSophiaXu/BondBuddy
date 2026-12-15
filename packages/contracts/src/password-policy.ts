import { Type } from '@sinclair/typebox';

/** Applies when setting a password; existing credentials keep their login behavior. */
export const PASSWORD_POLICY = { minLength: 8, maxLength: 32 } as const;
export const PASSWORD_HELP = '8–32 个字符，至少包含英文字母和数字，可使用特殊符号。';
export const NEW_PASSWORD_PATTERN = '^(?=.*[A-Za-z])(?=.*[0-9])[^\\u0000-\\u001f\\u007f]+$';
export const NewPasswordSchema = Type.String({
  ...PASSWORD_POLICY,
  pattern: NEW_PASSWORD_PATTERN,
  description: '8–32 characters, including an ASCII letter and a digit, without control characters. Sent over TLS; stored only as an Argon2id hash.'
});

const pattern = new RegExp(NEW_PASSWORD_PATTERN);
export function passwordValid(value: string): boolean {
  return typeof value === 'string' && value.length >= PASSWORD_POLICY.minLength &&
    value.length <= PASSWORD_POLICY.maxLength && pattern.test(value);
}
