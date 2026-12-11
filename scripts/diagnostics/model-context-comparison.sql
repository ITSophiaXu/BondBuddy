-- Read-only per-attempt comparison. psql -v owner_user_id=... -v run_id=... -f ...
-- This query never invokes a model. Historical null configuration means unknown.
SELECT e.run_id, e.logical_call_id, e.attempt_no, e.attempt_id,
       e.context_config->>'model_provider' AS model_provider,
       e.context_config->>'model_id' AS model_id,
       e.context_config->>'task_role' AS task_role,
       e.context_config->>'context_config_version' AS context_config_version,
       e.context_config->>'context_config_sha256' AS context_config_sha256,
       (e.context_config->>'context_window')::bigint AS context_window,
       (e.context_config->>'max_context_window')::bigint AS max_context_window,
       (e.context_config->>'auto_compact_token_limit')::bigint AS auto_compact_token_limit,
       e.context_config->>'profile_source' AS profile_source,
       e.model_config_version, e.release_sha, e.loaded_adapter_sha256,
       e.selected_config_sha256, e.effective_timeout_ms,
       a.status, a.usage_status, o.input_tokens, o.output_tokens,
       t.duration_ms, t.error_code, e.recorded_at
FROM bb_model_attempt_execution_configs e
JOIN bb_model_call_attempts a ON a.id=e.attempt_id AND a.owner_user_id=e.owner_user_id
LEFT JOIN bb_model_call_attempt_runtime t ON t.attempt_id=e.attempt_id
LEFT JOIN LATERAL (
 SELECT input_tokens,output_tokens FROM bb_provider_call_observations obs
 WHERE obs.attempt_id=e.attempt_id AND obs.owner_user_id=e.owner_user_id
 ORDER BY obs.observed_at DESC,obs.id DESC LIMIT 1
) o ON true
WHERE e.owner_user_id=:'owner_user_id' AND e.run_id=:'run_id'
ORDER BY e.recorded_at,e.logical_call_id,e.attempt_no;
