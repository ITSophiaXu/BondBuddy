-- Attempts written before direct telemetry was enabled keep a NULL measurement.
ALTER TABLE bb_model_call_attempt_runtime ADD COLUMN direct_docx_budget jsonb
  CHECK (direct_docx_budget IS NULL OR jsonb_typeof(direct_docx_budget) = 'object');
