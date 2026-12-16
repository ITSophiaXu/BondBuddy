-- Raw DOC ingress remains immutable; only validated derivatives become materials.
ALTER TABLE bb_material_versions ADD COLUMN source_document jsonb;
ALTER TABLE bb_material_versions ADD CONSTRAINT bb_material_legacy_doc_source CHECK(source_document IS NULL OR (
 jsonb_typeof(source_document)='object'
 AND source_document ?& ARRAY['filename','media_type','byte_size','sha256','object_key','converter_version']
 AND length(source_document->>'filename')>0 AND source_document->>'filename' ~* '\.doc$'
 AND source_document->>'media_type'='application/msword'
 AND source_document->>'converter_version'='legacy-docx-v1'
 AND source_document->>'sha256' ~ '^[a-f0-9]{64}$'
 AND (source_document->>'byte_size')::bigint BETWEEN 1 AND 104857600
 AND source_document->>'object_key' LIKE ('users/'||owner_user_id||'/projects/%')
 AND media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document') IS TRUE);
ALTER TABLE bb_upload_confirmations ADD COLUMN conversion_result jsonb;
CREATE INDEX bb_material_doc_source_key ON bb_material_versions(owner_user_id,(source_document->>'object_key')) WHERE source_document IS NOT NULL;
CREATE FUNCTION bb_guard_material_doc_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.source_document IS DISTINCT FROM OLD.source_document THEN RAISE EXCEPTION 'document source is immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER bb_material_doc_source_immutable BEFORE UPDATE OF source_document ON bb_material_versions FOR EACH ROW EXECUTE FUNCTION bb_guard_material_doc_source();
ALTER TABLE bb_storage_tombstones DROP CONSTRAINT bb_storage_tombstones_object_kind_check;
ALTER TABLE bb_storage_tombstones ADD CONSTRAINT bb_storage_tombstones_object_kind_check CHECK(object_kind IN ('material','material_source','orphan_upload','conversion_upload'));
ALTER TABLE bb_storage_tombstones DROP CONSTRAINT bb_storage_tombstones_check;
ALTER TABLE bb_storage_tombstones ADD CONSTRAINT bb_storage_tombstones_check CHECK(
 (object_kind IN ('material','material_source') AND material_id IS NOT NULL AND material_version IS NOT NULL AND upload_id IS NULL)
 OR (object_kind IN ('orphan_upload','conversion_upload') AND material_id IS NULL AND material_version IS NULL AND upload_id IS NOT NULL));
CREATE OR REPLACE FUNCTION bb_validate_storage_tombstone_target() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target RECORD;
BEGIN
 IF NEW.object_kind IN ('material','material_source') THEN
  SELECT deleted_at,CASE WHEN NEW.object_kind='material_source' THEN source_document->>'object_key' ELSE object_key END AS key,
   CASE WHEN NEW.object_kind='material_source' THEN source_document->>'sha256' ELSE btrim(sha256::text) END AS hash INTO target
   FROM bb_material_versions WHERE owner_user_id=NEW.owner_user_id AND project_id=NEW.project_id AND id=NEW.material_id AND version=NEW.material_version;
  IF NOT FOUND OR target.deleted_at IS NULL OR target.key IS DISTINCT FROM NEW.object_key OR lower(target.hash) IS DISTINCT FROM lower(btrim(NEW.sha256::text)) THEN
   RAISE EXCEPTION 'tombstone does not match deleted material or source' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT u.state,CASE WHEN NEW.object_kind='conversion_upload' THEN c.conversion_result->>'object_key' ELSE u.object_key END AS key,
   CASE WHEN NEW.object_kind='conversion_upload' THEN c.conversion_result->>'sha256' ELSE btrim(u.sha256::text) END AS hash INTO target
   FROM bb_uploads u LEFT JOIN bb_upload_confirmations c ON c.owner_user_id=u.owner_user_id AND c.upload_id=u.id
   WHERE u.owner_user_id=NEW.owner_user_id AND u.project_id=NEW.project_id AND u.id=NEW.upload_id;
  IF NOT FOUND OR target.state<>'deleting' OR target.key IS DISTINCT FROM NEW.object_key OR lower(target.hash) IS DISTINCT FROM lower(btrim(NEW.sha256::text))
   OR EXISTS(SELECT 1 FROM bb_material_versions m WHERE m.owner_user_id=NEW.owner_user_id AND m.upload_id=NEW.upload_id) THEN
   RAISE EXCEPTION 'tombstone does not match orphan upload or conversion' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION bb_record_doc_source_tombstone() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL AND NEW.source_document IS NOT NULL THEN
  INSERT INTO bb_storage_tombstones(id,owner_user_id,project_id,object_kind,material_id,material_version,object_key,sha256,requested_at)
  VALUES('doc-source-'||md5(NEW.owner_user_id||':'||NEW.id||':'||NEW.version::text),NEW.owner_user_id,NEW.project_id,'material_source',NEW.id,NEW.version,NEW.source_document->>'object_key',NEW.source_document->>'sha256',NEW.deleted_at)
  ON CONFLICT(object_key) DO NOTHING;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER bb_doc_source_deletion_tombstone AFTER UPDATE OF deleted_at ON bb_material_versions FOR EACH ROW EXECUTE FUNCTION bb_record_doc_source_tombstone();
CREATE FUNCTION bb_material_source_bytes_pinned(owner_id text,blob_key text) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT 1 FROM bb_material_versions m WHERE m.owner_user_id=owner_id AND m.source_document->>'object_key'=blob_key
  AND (m.deleted_at IS NULL OR bb_material_bytes_pinned(m.owner_user_id,m.project_id,m.id,m.version)))
$$;

CREATE FUNCTION bb_validate_material_doc_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.source_document IS NOT NULL AND NOT EXISTS(SELECT 1 FROM bb_uploads u WHERE u.owner_user_id=NEW.owner_user_id
  AND u.project_id=NEW.project_id AND u.filename=NEW.source_document->>'filename'
  AND u.object_key=NEW.source_document->>'object_key' AND u.sha256=NEW.source_document->>'sha256'
  AND u.byte_size=(NEW.source_document->>'byte_size')::bigint AND u.declared_media_type='application/msword' AND u.state<>'purged') THEN
  RAISE EXCEPTION 'converted document must name its exact original upload' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER bb_material_doc_source_valid BEFORE INSERT ON bb_material_versions FOR EACH ROW EXECUTE FUNCTION bb_validate_material_doc_source();

-- Reuse still proves the uploaded original, even though its usable material has
-- a different canonical hash/size. Ordinary receipts keep their exact rule.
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
     AND m.source_document->>'converter_version'='legacy-docx-v1'))
 ) THEN RAISE EXCEPTION 'invalid upload reuse receipt' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
