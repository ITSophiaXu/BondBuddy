-- Existing accounts never receive a second welcome event on later phone binding.
ALTER TABLE bb_users ADD COLUMN phone_verified_at timestamptz;
ALTER TABLE bb_registration_events ADD COLUMN phone_reward_pending boolean NOT NULL DEFAULT false;
-- The existing unique phone constraint covers active, disabled and closed accounts.
-- No phone login, numeric username migration, or retroactive phone verification is added.
CREATE TABLE bb_phone_verification_challenges (
 id text PRIMARY KEY,phone_e164 text NOT NULL CHECK(phone_e164 ~ '^\+861[3-9][0-9]{9}$'),
 purpose text NOT NULL CHECK(purpose IN ('bind_phone','password_reset')),
 user_id text REFERENCES bb_users(id),source_hash char(64) NOT NULL,code_mac char(64) NOT NULL,
 issued_at timestamptz NOT NULL DEFAULT now(),expires_at timestamptz NOT NULL,
 state text NOT NULL DEFAULT 'sending' CHECK(state IN ('sending','sent','failed','invalidated','unavailable')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5),consumed_at timestamptz
);
CREATE INDEX bb_phone_verification_time_idx ON bb_phone_verification_challenges(issued_at DESC);
CREATE INDEX bb_phone_verification_number_idx ON bb_phone_verification_challenges(phone_e164,issued_at DESC);
CREATE INDEX bb_phone_verification_source_idx ON bb_phone_verification_challenges(source_hash,issued_at DESC);
CREATE INDEX bb_phone_verification_owner_idx ON bb_phone_verification_challenges(user_id,issued_at DESC);
