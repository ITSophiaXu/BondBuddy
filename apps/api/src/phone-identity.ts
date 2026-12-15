import { Problem } from './data.js';
import { PHONE_NUMBER_PATTERN } from '@bondbuddy/contracts';

/** Local and +86 input bind the same phone; phones are never login credentials. */
export function normalizePhone(raw: string): string {
  if (!new RegExp(PHONE_NUMBER_PATTERN).test(raw)) throw new Problem(422, 'VALIDATION_FAILED', 'A mainland China mobile number is required');
  return raw.startsWith('+86') ? raw : `+86${raw}`;
}
