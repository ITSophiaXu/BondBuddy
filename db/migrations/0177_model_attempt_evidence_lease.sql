-- Bind diagnostic-only cancellation finalization to the execution that started the call.
-- Existing attempts intentionally stay unbound; no lease provenance can be reconstructed.
ALTER TABLE bb_model_call_attempts
 ADD COLUMN evidence_lease_sha256 char(64),
 ADD COLUMN evidence_job_attempt integer,
 ADD CONSTRAINT bb_model_attempt_evidence_lease_pair CHECK (
  (evidence_lease_sha256 IS NULL AND evidence_job_attempt IS NULL) OR
  (evidence_lease_sha256 IS NOT NULL AND evidence_lease_sha256 ~ '^[a-f0-9]{64}$'
   AND evidence_job_attempt IS NOT NULL AND evidence_job_attempt>=0)
 );
