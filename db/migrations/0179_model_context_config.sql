-- Immutable, pre-spawn effective context policy; null means legacy/unrecorded, never zero.
ALTER TABLE bb_model_attempt_execution_configs ADD COLUMN context_config jsonb
 CHECK(context_config IS NULL OR jsonb_typeof(context_config)='object');
ALTER TABLE bb_review_assistant_attempts ADD COLUMN execution_config jsonb
 CHECK(execution_config IS NULL OR jsonb_typeof(execution_config)='object');
