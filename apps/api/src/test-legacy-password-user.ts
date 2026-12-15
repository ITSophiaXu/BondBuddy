import * as argon2 from 'argon2';
import type { FastifyInstance } from 'fastify';
import type { Pool } from 'pg';
import type { Response } from 'light-my-request';
import { passwordOptions } from './auth.js';
import { transaction, uid } from './data.js';

/** Offline fixture for pre-existing username accounts. There is intentionally no public username signup route. */
export async function legacyPasswordUser(pool: Pool, app: FastifyInstance, origin: string, username: string, password: string, terms = 'synthetic-v1'): Promise<Response> {
  await transaction(pool, async c => {
    const user = uid(), event = uid();
    await c.query('INSERT INTO bb_users(id,username) VALUES($1,$2)', [user, username.toLowerCase()]);
    await c.query('INSERT INTO bb_password_credentials(user_id,password_hash) VALUES($1,$2)', [user, await argon2.hash(password, passwordOptions)]);
    await c.query('INSERT INTO bb_registration_events(user_id,event_id) VALUES($1,$2)', [user, event]);
    await c.query('INSERT INTO bb_agreement_acceptances(user_id,terms_version,registration_event_id) VALUES($1,$2,$3)', [user, terms, event]);
    await c.query("INSERT INTO bb_outbox(id,owner_user_id,aggregate_type,aggregate_id,event_type,payload) VALUES($1,$2,'user',$2,'user.registered',$3)", [event, user, {user_id:user,registration_event_id:event}]);
  });
  return app.inject({ method: 'POST', url: '/api/v1/auth/login', headers: { origin }, payload: { username, password } });
}
