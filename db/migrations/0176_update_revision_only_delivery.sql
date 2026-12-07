-- New update inputs settle one canonical revision; all older policies keep both Word requirements.
-- No historical input, reservation, charge or artifact is rewritten.
CREATE OR REPLACE FUNCTION bb_update_word_delivery_ready(r bb_runs) RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE pair jsonb; single boolean; artifact text; required_ids text[];
BEGIN
  SELECT r.task_kind='update' AND manifest#>>'{authoring,word_delivery_policy}'='revision_only_v1' INTO single
    FROM bb_input_revisions WHERE owner_user_id=r.owner_user_id AND project_id=r.project_id AND revision=r.input_revision;
  SELECT checkpoint#>'{stages,word_delivery_pair}' INTO pair FROM bb_jobs WHERE owner_user_id=r.owner_user_id AND run_id=r.id;
  IF pair->>'revision_artifact_id' IS NULL OR r.artifact_id IS DISTINCT FROM pair->>'revision_artifact_id' THEN RETURN false; END IF;
  IF single IS TRUE THEN
    IF pair->>'delivery_policy' IS DISTINCT FROM 'generated_revision_v1' OR pair ? 'clean_artifact_id' THEN RETURN false; END IF;
    required_ids:=ARRAY[pair->>'revision_artifact_id'];
  ELSE
    IF pair->>'clean_artifact_id' IS NULL OR pair->>'delivery_policy'='generated_revision_v1' THEN RETURN false; END IF;
    required_ids:=ARRAY[pair->>'revision_artifact_id',pair->>'clean_artifact_id'];
  END IF;
  FOREACH artifact IN ARRAY required_ids LOOP
    IF NOT EXISTS(SELECT 1 FROM bb_artifact_versions v JOIN bb_word_delivery_evidence e ON e.id=v.word_delivery_evidence_id
      WHERE v.id=artifact AND v.owner_user_id=r.owner_user_id AND v.run_id=r.id AND v.delivery_status='available' AND v.quality_status='passed'
        AND (v.id<>r.artifact_id OR v.version=r.artifact_version)
        AND e.owner_user_id=v.owner_user_id AND e.run_id=v.run_id AND e.artifact_id=v.id AND e.artifact_version=v.version
        AND e.quality_status='passed' AND e.delivery_code='readback_verified' AND e.delivery_status='available'
        AND e.readback_sha256=v.sha256 AND e.candidate_sha256=v.sha256 AND e.readback_byte_size=e.byte_size)
    THEN RETURN false; END IF;
  END LOOP;
  RETURN true;
END; $$;

-- Patch only the update delivery guard of the installed finalizer, retaining review,
-- M4, refunds, expired lots, historical recovery and credit-account serialization.
DO $$ DECLARE definition text; old_guard text := $guard$    IF pair->>'revision_artifact_id' IS NULL OR pair->>'clean_artifact_id' IS NULL OR NEW.artifact_id IS DISTINCT FROM pair->>'revision_artifact_id' THEN
      RAISE EXCEPTION 'Both generated Word files required for fixed-price settlement' USING ERRCODE='23514';
    END IF;
    FOREACH artifact IN ARRAY ARRAY[pair->>'revision_artifact_id',pair->>'clean_artifact_id'] LOOP
      IF NOT EXISTS(SELECT 1 FROM bb_artifact_versions v JOIN bb_word_delivery_evidence e ON e.id=v.word_delivery_evidence_id
        WHERE v.id=artifact AND v.owner_user_id=NEW.owner_user_id AND v.run_id=NEW.id AND v.delivery_status='available'
        AND e.owner_user_id=v.owner_user_id AND e.run_id=v.run_id AND e.artifact_id=v.id AND e.artifact_version=v.version
        AND e.delivery_code='readback_verified' AND e.delivery_status='available' AND e.readback_sha256=v.sha256 AND e.candidate_sha256=v.sha256)
      THEN RAISE EXCEPTION 'Word delivery unavailable for settlement' USING ERRCODE='23514'; END IF;
    END LOOP;$guard$;
new_guard text := $guard$    IF NOT bb_update_word_delivery_ready(NEW) THEN
      RAISE EXCEPTION 'Locked Word delivery policy not satisfied for fixed-price settlement' USING ERRCODE='23514';
    END IF;$guard$;
BEGIN
  old_guard:=replace(old_guard,chr(13),'');
  new_guard:=replace(new_guard,chr(13),'');
  SELECT replace(pg_get_functiondef('bb_credit_finalize_run()'::regprocedure),chr(13),'') INTO definition;
  IF strpos(definition,new_guard)>0 THEN RETURN; END IF;
  IF strpos(definition,old_guard)=0 THEN RAISE EXCEPTION 'Unexpected update credit finalizer definition'; END IF;
  EXECUTE replace(definition,old_guard,new_guard);
END $$;
