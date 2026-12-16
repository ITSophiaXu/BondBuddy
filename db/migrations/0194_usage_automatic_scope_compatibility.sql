-- Refs #2045. Preserve the existing automatic-scope guard and extend only
-- its fixed-price reservation predicate for an immutable usage reservation.
-- No rate, quote, wallet balance, history, or trigger is rewritten/disabled.
DO $migration$
DECLARE definition text; marker text := 'h.points=s.amount_fen'; replacement text := $predicate$
((h.billing_policy <> 'llm_usage_markup_v1' AND h.points=s.amount_fen)
 OR (h.billing_policy='llm_usage_markup_v1' AND h.usage_snapshot IS NOT NULL
  AND h.usage_snapshot ? 'cap_points'
  AND h.points=COALESCE((h.usage_snapshot->>'cap_points')::bigint,0)
  AND h.points<=s.amount_fen
  AND EXISTS(SELECT 1 FROM bb_credit_quotes source_quote
   WHERE source_quote.id=h.quote_id AND source_quote.owner_user_id=h.owner_user_id
    AND source_quote.project_id=r.project_id AND source_quote.input_revision=r.input_revision
    AND source_quote.input_hash=r.input_hash
    -- Older capped-wallet schemas pin the snapshot only on the reservation.
    -- Where quotes also pin it, require the entire immutable snapshot to match.
    AND (NOT (to_jsonb(source_quote) ? 'usage_snapshot')
     OR to_jsonb(source_quote)->'usage_snapshot'=h.usage_snapshot))))
$predicate$;
BEGIN
 SELECT pg_get_functiondef('bb_automatic_scope_run_guard()'::regprocedure) INTO definition;
 IF (length(definition)-length(replace(definition,marker,'')))/length(marker) <> 1 THEN
  RAISE EXCEPTION 'Unexpected automatic-scope reservation predicate';
 END IF;
 EXECUTE replace(definition,marker,replacement);
END
$migration$;
