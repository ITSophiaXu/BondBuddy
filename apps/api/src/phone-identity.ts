import { Problem } from './data.js';

/** Mainland mobile registration; +86 and local input resolve to one identity. */
export function normalizePhone(raw: string): string {
  if (!/^(?:\+86)?1[3-9][0-9]{9}$/.test(raw)) throw new Problem(422, 'VALIDATION_FAILED', 'A mainland China mobile number is required');
  return raw.startsWith('+86') ? raw : `+86${raw}`;
}

export function loginIdentity(raw: string): string {
  if (/^(?:\+86)?1[3-9][0-9]{9}$/.test(raw)) return normalizePhone(raw).slice(3);
  const value = raw.toLowerCase();
  if (!/^[a-z][a-z0-9_]{2,31}$/.test(value)) throw new Problem(422, 'VALIDATION_FAILED', 'Invalid login identity');
  return value;
}
