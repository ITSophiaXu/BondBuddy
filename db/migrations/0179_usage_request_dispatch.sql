-- #1992: authoritative upstream dispatch, distinct from attempt/gateway arrival time.
-- 0178 is reserved by the existing #1980 evidence PR; no default live pricing.
ALTER TABLE bb_model_http_request_usage ADD COLUMN dispatched_at timestamptz;
