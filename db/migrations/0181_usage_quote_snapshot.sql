-- Only newly quoted, explicitly allowlisted authoring tasks can enroll.
ALTER TABLE bb_credit_quotes ADD COLUMN usage_snapshot jsonb;
CREATE FUNCTION bb_usage_quote_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
 IF NEW.usage_snapshot IS DISTINCT FROM OLD.usage_snapshot THEN RAISE EXCEPTION 'Usage quote snapshot is immutable' USING ERRCODE='23514'; END IF; RETURN NEW;
END $$;
CREATE TRIGGER bb_usage_quote_locked BEFORE UPDATE ON bb_credit_quotes FOR EACH ROW EXECUTE FUNCTION bb_usage_quote_guard();
ALTER TABLE bb_project_qa_drafts ADD COLUMN usage_snapshot jsonb;
