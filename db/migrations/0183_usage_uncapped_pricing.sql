-- New usage snapshots explicitly set cap/budget to JSON null. Historical capped
-- snapshots and all fixed-price policies retain their existing rights and checks.
ALTER TABLE bb_credit_reservations DROP CONSTRAINT bb_credit_reservations_points_check;
ALTER TABLE bb_credit_reservations ADD CONSTRAINT bb_credit_reservations_points_check
 CHECK(points>0 OR (points=0 AND billing_policy='llm_usage_markup_v1'
  AND COALESCE(usage_snapshot->'cap_points'='null'::jsonb,false)));
ALTER TABLE bb_credit_reservations DROP CONSTRAINT bb_credit_reservations_check;
ALTER TABLE bb_credit_reservations ADD CONSTRAINT bb_credit_reservations_charged_points_check
 CHECK(charged_points>=0 AND (charged_points<=points OR
  (billing_policy='llm_usage_markup_v1' AND COALESCE(usage_snapshot->'cap_points'='null'::jsonb,false))));
ALTER TABLE bb_credit_reservations ADD CONSTRAINT bb_usage_price_limit_shape
 CHECK(billing_policy<>'llm_usage_markup_v1' OR COALESCE(
  CASE WHEN usage_snapshot->'cap_points'='null'::jsonb
   THEN points=0 AND usage_snapshot->'budget_points'='null'::jsonb
   ELSE jsonb_typeof(usage_snapshot->'cap_points')='string'
    AND points::text=usage_snapshot->>'cap_points' END,false));

-- Broaden the scoped QA branch only for explicitly uncapped usage. Keep the
-- operation/input/owner/count proof, as well as every legacy quote guard.
DO $$ DECLARE definition text; marker text; BEGIN
 SELECT replace(pg_get_functiondef('bb_credit_reservation_quote_guard()'::regprocedure),chr(13),'') INTO definition;
 marker:='AND q.points>=NEW.points
   AND NEW.usage_snapshot->>''cap_points''=NEW.points::text';
 -- The saved function and this multiline literal must use the same newline form.
 marker:=replace(marker,chr(13),'');
 IF (length(definition)-length(replace(definition,marker,'')))/length(marker)<>1
 THEN RAISE EXCEPTION 'Unexpected usage QA guard anchor'; END IF;
 definition:=replace(definition,marker,
 'AND ((NEW.usage_snapshot->''cap_points''=''null''::jsonb AND NEW.points=0)
   OR (q.points>=NEW.points AND NEW.usage_snapshot->>''cap_points''=NEW.points::text))');
 EXECUTE definition;
 SELECT replace(pg_get_functiondef('bb_credit_reservation_quote_guard()'::regprocedure),chr(13),'') INTO definition;
 IF position('NEW.usage_snapshot->''cap_points''=''null''::jsonb AND NEW.points=0' IN definition)=0
 THEN RAISE EXCEPTION 'Uncapped QA guard missing'; END IF;
END $$;

-- Automatic catalog quotes can enroll into usage billing, with an exact owned
-- immutable snapshot. Manually accepted RMB contracts keep on-delivery policy.
DO $$ DECLARE definition text; marker text:='BEGIN'; BEGIN
 SELECT replace(pg_get_functiondef('bb_outcome_reservation_guard()'::regprocedure),chr(13),'') INTO definition;
 IF (length(definition)-length(replace(definition,marker,'')))/length(marker)<>1
 THEN RAISE EXCEPTION 'Unexpected outcome reservation guard'; END IF;
 definition:=replace(definition,marker,$guard$BEGIN
 IF NEW.billing_policy='llm_usage_markup_v1'
  AND NEW.usage_snapshot->'cap_points'='null'::jsonb AND NEW.points=0
  AND EXISTS(SELECT 1 FROM bb_credit_quotes q JOIN bb_runs r
   ON r.owner_user_id=q.owner_user_id AND r.id=NEW.run_id
   WHERE q.id=NEW.quote_id AND q.owner_user_id=NEW.owner_user_id
    AND q.project_id=r.project_id AND q.input_revision=r.input_revision
    AND q.input_hash=r.input_hash AND q.usage_snapshot=NEW.usage_snapshot
    AND bb_is_automatic_price_version(q.price_version))
 THEN RETURN NEW; END IF;
$guard$);
 EXECUTE definition;
 SELECT replace(pg_get_functiondef('bb_outcome_reservation_guard()'::regprocedure),chr(13),'') INTO definition;
 IF position('q.usage_snapshot=NEW.usage_snapshot' IN definition)=0
 THEN RAISE EXCEPTION 'Uncapped automatic quote guard missing'; END IF;
END $$;
