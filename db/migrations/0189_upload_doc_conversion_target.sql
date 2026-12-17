-- QA can attach to any project kind. Pin explicit normalization at upload creation.
ALTER TABLE bb_uploads ADD COLUMN conversion_target text CHECK(conversion_target IS NULL OR (conversion_target='docx' AND declared_media_type='application/msword' AND filename ~* '\.doc$'));
CREATE FUNCTION bb_guard_upload_conversion_target() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.conversion_target IS DISTINCT FROM OLD.conversion_target THEN RAISE EXCEPTION 'upload conversion target is immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER bb_upload_conversion_target_immutable BEFORE UPDATE OF conversion_target ON bb_uploads FOR EACH ROW EXECUTE FUNCTION bb_guard_upload_conversion_target();
