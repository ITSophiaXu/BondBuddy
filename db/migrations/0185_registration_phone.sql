-- Registration collects a phone before SMS verification is available.
-- Unverified submissions do not reserve the verified unique identity or unlock rewards/recovery.
ALTER TABLE bb_users ADD COLUMN registration_phone_e164 text
 CHECK(registration_phone_e164 IS NULL OR registration_phone_e164 ~ '^\+861[3-9][0-9]{9}$');
