-- Expand immutable source/canonical identities without rewriting existing DOC records.
ALTER TABLE bb_material_versions DROP CONSTRAINT bb_material_legacy_doc_source;
ALTER TABLE bb_material_versions ADD CONSTRAINT bb_material_legacy_doc_source CHECK(source_document IS NULL OR (
 jsonb_typeof(source_document)='object'
 AND source_document ?& ARRAY['filename','media_type','byte_size','sha256','object_key','converter_version']
 AND length(source_document->>'filename')>0
 AND source_document->>'sha256' ~ '^[a-f0-9]{64}$'
 AND (source_document->>'byte_size')::bigint BETWEEN 1 AND 104857600
 AND source_document->>'object_key' LIKE ('users/'||owner_user_id||'/projects/%')
 AND ((source_document->>'filename' ~* '\.doc$' AND source_document->>'media_type'='application/msword'
       AND source_document->>'converter_version'='legacy-docx-v1' AND media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
   OR (source_document->>'filename' ~* '\.xls$' AND source_document->>'media_type'='application/vnd.ms-excel'
       AND source_document->>'converter_version'='legacy-xlsx-v1' AND media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))) IS TRUE);
-- 0189 used an unnamed multi-column CHECK; PostgreSQL chooses its name.
-- Resolve that exact check by the conversion_target attribute, never by a guessed suffix.
DO $$ DECLARE checks text[]; BEGIN
 SELECT array_agg(c.conname) INTO checks FROM pg_constraint c
 WHERE c.conrelid='bb_uploads'::regclass AND c.contype='c'
 AND (SELECT attnum FROM pg_attribute WHERE attrelid=c.conrelid AND attname='conversion_target')=ANY(c.conkey);
 IF coalesce(cardinality(checks),0)<>1 THEN RAISE EXCEPTION 'expected one upload conversion target check'; END IF;
 EXECUTE format('ALTER TABLE bb_uploads DROP CONSTRAINT %I',checks[1]);
END $$;
ALTER TABLE bb_uploads ADD CONSTRAINT bb_uploads_conversion_target_check CHECK(conversion_target IS NULL OR
 (conversion_target='docx' AND declared_media_type='application/msword' AND filename ~* '\.doc$') OR
 (conversion_target='xlsx' AND declared_media_type='application/vnd.ms-excel' AND filename ~* '\.xls$'));
CREATE OR REPLACE FUNCTION bb_validate_material_doc_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.source_document IS NOT NULL AND NOT EXISTS(SELECT 1 FROM bb_uploads u WHERE u.owner_user_id=NEW.owner_user_id
  AND u.project_id=NEW.project_id AND u.filename=NEW.source_document->>'filename'
  AND u.object_key=NEW.source_document->>'object_key' AND u.sha256=NEW.source_document->>'sha256'
  AND u.byte_size=(NEW.source_document->>'byte_size')::bigint AND u.declared_media_type=NEW.source_document->>'media_type' AND u.state<>'purged') THEN
  RAISE EXCEPTION 'converted document must name its exact original upload' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION bb_guard_upload_reuse() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS (
  SELECT 1 FROM bb_uploads u JOIN bb_material_versions m ON m.owner_user_id=u.owner_user_id AND m.project_id=u.project_id
  WHERE u.id=NEW.upload_id AND u.owner_user_id=NEW.owner_user_id AND u.project_id=NEW.project_id
   AND u.state='received' AND u.received_sha256=u.sha256 AND u.received_bytes=u.byte_size
   AND m.id=NEW.material_id AND m.version=NEW.material_version AND m.deleted_at IS NULL AND m.upload_id<>u.id AND m.role=u.role
   AND ((m.sha256=u.sha256 AND m.byte_size=u.byte_size AND m.media_type=u.declared_media_type)
    OR (u.declared_media_type='application/msword' AND m.media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
     AND m.source_document->>'sha256'=btrim(u.sha256::text) AND (m.source_document->>'byte_size')::bigint=u.byte_size
     AND m.source_document->>'converter_version'='legacy-docx-v1')
    OR (u.declared_media_type='application/vnd.ms-excel' AND m.media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
     AND m.source_document->>'sha256'=btrim(u.sha256::text) AND (m.source_document->>'byte_size')::bigint=u.byte_size
     AND m.source_document->>'converter_version'='legacy-xlsx-v1'))
 ) THEN RAISE EXCEPTION 'invalid upload reuse receipt' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
