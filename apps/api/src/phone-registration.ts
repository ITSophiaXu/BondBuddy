import { createHmac, randomInt, timingSafeEqual } from 'node:crypto';
import type { Pool, PoolClient } from 'pg';
import { digest, Problem, transaction, uid } from './data.js';
import { normalizePhone } from './phone-identity.js';
import type { PhoneRegistration } from './tencent-sms.js';

const invalid = () => new Problem(422, 'CHALLENGE_INVALID', 'Verification code is invalid or expired; request a new code');
export const phoneCodeMac = (secret: string, id: string, phone: string, code: string) =>
  createHmac('sha256', secret).update(JSON.stringify([id, phone, code])).digest('hex');

export async function issuePhoneChallenge(pool: Pool, config: PhoneRegistration, raw: string, ip: string) {
  const phone = normalizePhone(raw), id = uid(), code = String(randomInt(0, 1_000_000)).padStart(6, '0');
  const source = digest(ip), expires = new Date(Date.now() + 300_000);
  await transaction(pool, async c => {
    // Reserve capacity before sending, across API processes. Failed/time-out sends count too.
    await c.query("SELECT pg_advisory_xact_lock(hashtextextended('phone-registration-send',0))");
    await c.query("DELETE FROM bb_phone_registration_challenges WHERE issued_at<now()-interval '30 days'");
    const q = await c.query(`SELECT
      count(*) FILTER(WHERE phone_e164=$1 AND issued_at>now()-interval '60 seconds')::int AS cooldown,
      count(*) FILTER(WHERE phone_e164=$1 AND issued_at>now()-interval '1 hour')::int AS phone_hour,
      count(*) FILTER(WHERE phone_e164=$1)::int AS phone_day,
      count(*) FILTER(WHERE source_hash=$2 AND issued_at>now()-interval '1 hour')::int AS source_hour,
      count(*) FILTER(WHERE source_hash=$2)::int AS source_day, count(*)::int AS total
      FROM bb_phone_registration_challenges WHERE issued_at>now()-interval '24 hours'`, [phone, source]);
    const n = q.rows[0];
    if (n.cooldown || n.phone_hour >= 5 || n.phone_day >= 10 || n.source_hour >= 20 || n.source_day >= 50 || n.total >= 500)
      throw new Problem(429, 'RATE_LIMITED', 'Please wait before requesting another verification code');
    await c.query("UPDATE bb_phone_registration_challenges SET state='invalidated' WHERE phone_e164=$1 AND state IN ('sending','sent') AND consumed_at IS NULL", [phone]);
    await c.query(`INSERT INTO bb_phone_registration_challenges(id,phone_e164,source_hash,code_mac,expires_at)
      VALUES($1,$2,$3,$4,$5)`, [id, phone, source, phoneCodeMac(config.codeSecret, id, phone, code), expires]);
  });
  try {
    await config.transport.send({ phone, code, challengeId: id });
    await pool.query("UPDATE bb_phone_registration_challenges SET state='sent' WHERE id=$1 AND state='sending'", [id]);
  } catch {
    await pool.query("UPDATE bb_phone_registration_challenges SET state='failed' WHERE id=$1 AND state='sending'", [id]);
    throw new Problem(503, 'DATA_UNAVAILABLE', 'Verification SMS could not be sent; please try again later');
  }
  return { challenge_id: id, expires_at: expires.toISOString(), retry_after_seconds: 60 };
}

/** Return failures, rather than throw, so attempt/consumption updates commit with the caller's transaction. */
export async function consumePhoneChallenge(c: PoolClient, config: PhoneRegistration, input: { phone: string; challenge_id: string; code: string }): Promise<Problem | null> {
  const q = await c.query(`SELECT *,expires_at>now() AS unexpired FROM bb_phone_registration_challenges
    WHERE id=$1 AND phone_e164=$2 FOR UPDATE`, [input.challenge_id, input.phone]);
  const row = q.rows[0];
  if (!row || row.state !== 'sent' || !row.unexpired || row.consumed_at || row.attempts >= 5) return invalid();
  const mac = phoneCodeMac(config.codeSecret, input.challenge_id, input.phone, input.code);
  if (!timingSafeEqual(Buffer.from(row.code_mac, 'hex'), Buffer.from(mac, 'hex'))) {
    await c.query("UPDATE bb_phone_registration_challenges SET attempts=attempts+1,state=CASE WHEN attempts>=4 THEN 'invalidated' ELSE state END WHERE id=$1", [input.challenge_id]);
    return invalid();
  }
  await c.query('UPDATE bb_phone_registration_challenges SET consumed_at=now() WHERE id=$1', [input.challenge_id]);
  return null;
}
