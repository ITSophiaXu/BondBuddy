-- Registration codes prove the proposed username and phone before an account exists.
ALTER TABLE bb_phone_verification_challenges ADD COLUMN registration_username text;
ALTER TABLE bb_phone_verification_challenges ADD COLUMN provider_error_code text;
ALTER TABLE bb_phone_verification_challenges DROP CONSTRAINT bb_phone_verification_challenges_purpose_check;
ALTER TABLE bb_phone_verification_challenges ADD CONSTRAINT bb_phone_verification_challenges_purpose_check CHECK(purpose IN ('bind_phone','password_reset','register_phone'));
ALTER TABLE bb_phone_verification_challenges ADD CONSTRAINT bb_phone_registration_scope_check CHECK((purpose='register_phone')=(registration_username IS NOT NULL));
CREATE INDEX bb_phone_verification_registration_idx ON bb_phone_verification_challenges(registration_username,issued_at DESC) WHERE registration_username IS NOT NULL;
