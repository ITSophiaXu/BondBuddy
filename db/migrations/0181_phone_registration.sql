-- Phone usernames are canonical mainland numbers; old ASCII usernames remain valid.
ALTER TABLE bb_users DROP CONSTRAINT bb_username_format;
ALTER TABLE bb_users ADD CONSTRAINT bb_username_format CHECK (
 username IS NULL OR username ~ '^[a-z][a-z0-9_]{2,31}$'
 OR (username ~ '^1[3-9][0-9]{9}$' AND phone_e164 IS NOT NULL AND phone_e164='+86'||username)
);
ALTER TABLE bb_users ADD COLUMN phone_verified_at timestamptz;
-- Historical phone rows are not retroactively labelled verified. The existing UNIQUE(phone_e164)
-- includes disabled/closed users, so closing an account never releases it for another welcome event.
CREATE TABLE bb_phone_registration_challenges (
 id text PRIMARY KEY, phone_e164 text NOT NULL CHECK(phone_e164 ~ '^\+861[3-9][0-9]{9}$'),
 source_hash char(64) NOT NULL, code_mac char(64) NOT NULL,
 issued_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
 state text NOT NULL DEFAULT 'sending' CHECK(state IN ('sending','sent','failed','invalidated')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5), consumed_at timestamptz
);
CREATE INDEX bb_phone_registration_rate_idx ON bb_phone_registration_challenges(issued_at DESC);
CREATE INDEX bb_phone_registration_number_idx ON bb_phone_registration_challenges(phone_e164,issued_at DESC);
CREATE INDEX bb_phone_registration_source_idx ON bb_phone_registration_challenges(source_hash,issued_at DESC);
