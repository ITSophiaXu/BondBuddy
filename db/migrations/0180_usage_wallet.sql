-- Opt-in only: no old reservation/quote/credit right is reinterpreted.
ALTER TABLE bb_credit_reservations DROP CONSTRAINT bb_credit_reservations_billing_policy_check;
ALTER TABLE bb_credit_reservations ADD CONSTRAINT bb_credit_reservations_billing_policy_check
 CHECK(billing_policy IN ('on_delivery','authoring_progress_v1','authoring_balance_v2','llm_usage_markup_v1'));
ALTER TABLE bb_credit_reservations ADD COLUMN usage_snapshot jsonb;
ALTER TABLE bb_credit_reservations ADD COLUMN usage_cost_units numeric(80,0) NOT NULL DEFAULT 0 CHECK(usage_cost_units>=0);
ALTER TABLE bb_credit_reservations ADD COLUMN usage_refunded_points bigint NOT NULL DEFAULT 0 CHECK(usage_refunded_points>=0);
ALTER TABLE bb_credit_reservations ADD CONSTRAINT bb_usage_snapshot_required CHECK((billing_policy='llm_usage_markup_v1')=(usage_snapshot IS NOT NULL));
CREATE FUNCTION bb_usage_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
 IF OLD.usage_snapshot IS NOT NULL AND ROW(NEW.usage_snapshot,NEW.points,NEW.owner_user_id,NEW.run_id,NEW.quote_id,NEW.billing_policy)
 IS DISTINCT FROM ROW(OLD.usage_snapshot,OLD.points,OLD.owner_user_id,OLD.run_id,OLD.quote_id,OLD.billing_policy)
 THEN RAISE EXCEPTION 'Usage billing snapshot is immutable' USING ERRCODE='23514'; END IF; RETURN NEW;
END $$;
CREATE TRIGGER bb_usage_snapshot_locked BEFORE UPDATE ON bb_credit_reservations FOR EACH ROW EXECUTE FUNCTION bb_usage_snapshot_guard();
CREATE TABLE bb_usage_request_billing (
 reservation_id text NOT NULL REFERENCES bb_credit_reservations(id),request_key text NOT NULL,
 max_cost_units numeric(80,0) NOT NULL CHECK(max_cost_units>=0),held_points bigint NOT NULL CHECK(held_points>=0),
 eligible boolean NOT NULL,state text NOT NULL CHECK(state IN ('prepared','priced','unknown')),
 cost_units numeric(80,0),billed_cost_units numeric(80,0),receipt_hash text,created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(reservation_id,request_key),CHECK(cost_units IS NULL OR cost_units>=0),CHECK(billed_cost_units IS NULL OR billed_cost_units>=0)
);
-- Keep the existing terminal delivery checks, but settle this policy separately.
-- Accounting retries must not roll back an already verified generated artifact.
DO $$ DECLARE definition text; marker text; BEGIN
 SELECT replace(pg_get_functiondef('bb_credit_finalize_run()'::regprocedure),chr(13),'') INTO definition;
 marker:='PERFORM bb_assert_wallet_writable(NEW.owner_user_id);';
 IF (length(definition)-length(replace(definition,marker,'')))/length(marker)<>1 THEN RAISE EXCEPTION 'Unexpected wallet safety anchor'; END IF;
 definition:=replace(definition,marker,'IF NOT EXISTS(SELECT 1 FROM bb_credit_reservations WHERE id=NEW.reservation_id AND billing_policy=''llm_usage_markup_v1'') THEN '||marker||' END IF;');
 marker:='IF r.billing_policy=''authoring_balance_v2'' THEN';
 IF (length(definition)-length(replace(definition,marker,'')))/length(marker)<>1 THEN RAISE EXCEPTION 'Unexpected dynamic finalizer anchor'; END IF;
 definition:=replace(definition,marker,'IF r.billing_policy=''llm_usage_markup_v1'' THEN RETURN NEW; END IF; '||marker);
 IF position('IF r.billing_policy=''llm_usage_markup_v1'' THEN RETURN NEW; END IF;' IN definition)=0 THEN RAISE EXCEPTION 'Usage finalizer branch missing before install'; END IF;
 EXECUTE definition;
 SELECT pg_get_functiondef('bb_credit_finalize_run()'::regprocedure) INTO definition;
 IF position('IF r.billing_policy=''llm_usage_markup_v1'' THEN RETURN NEW; END IF;' IN definition)=0 THEN RAISE EXCEPTION 'Usage finalizer branch missing after install'; END IF;
END $$;
