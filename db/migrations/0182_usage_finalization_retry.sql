ALTER TABLE bb_credit_reservations ADD COLUMN usage_finalize_attempts integer NOT NULL DEFAULT 0 CHECK(usage_finalize_attempts>=0);
ALTER TABLE bb_credit_reservations ADD COLUMN usage_finalize_next_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE bb_credit_reservations ADD COLUMN usage_finalize_last_error text;
CREATE INDEX bb_usage_finalize_due ON bb_credit_reservations(usage_finalize_next_at,created_at,id)
 WHERE billing_policy='llm_usage_markup_v1' AND state='held';

-- Only this new policy can use an equally owned/pinned QA quote at a lower cap.
DO $$ DECLARE definition text; marker text := 'THEN RAISE EXCEPTION ''Owned immutable quote required'''; BEGIN
 SELECT pg_get_functiondef('bb_credit_reservation_quote_guard()'::regprocedure) INTO definition;
 IF (length(definition)-length(replace(definition,marker,'')))/length(marker)<>1 THEN RAISE EXCEPTION 'Unexpected QA quote guard anchor'; END IF;
 definition:=replace(definition,marker,$guard$AND NOT EXISTS(
  SELECT 1 FROM bb_project_qa_quotes q JOIN bb_project_qa_runs i ON i.run_id=q.run_id AND i.owner_user_id=q.owner_user_id
  JOIN bb_runs r ON r.id=i.run_id AND r.owner_user_id=i.owner_user_id
  WHERE NEW.billing_policy='llm_usage_markup_v1' AND q.owner_user_id=NEW.owner_user_id
   AND q.id=NEW.quote_id AND q.run_id=NEW.run_id AND q.points>=NEW.points
   AND NEW.usage_snapshot->>'cap_points'=NEW.points::text
   AND i.operation='answer' AND i.input_hash=q.input_hash AND r.input_hash=q.input_hash AND r.project_id=i.project_id
   AND CASE WHEN jsonb_typeof(i.manifest->'questions')='array' THEN jsonb_array_length(i.manifest->'questions')=q.question_count ELSE false END)
 THEN RAISE EXCEPTION 'Owned immutable quote required'$guard$);
 EXECUTE definition;
 SELECT pg_get_functiondef('bb_credit_reservation_quote_guard()'::regprocedure) INTO definition;
 IF position('NEW.billing_policy=''llm_usage_markup_v1''' IN definition)=0 THEN RAISE EXCEPTION 'Usage QA quote guard missing'; END IF;
END $$;
