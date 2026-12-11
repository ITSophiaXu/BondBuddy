-- Content-free metadata alongside the existing per-request usage stream.
ALTER TABLE bb_model_http_request_usage
 ADD COLUMN request_class text CHECK(request_class IN ('ordinary','compaction','unknown')),
 ADD COLUMN request_shape jsonb CHECK(request_shape IS NULL OR pg_column_size(request_shape)<=32768),
 ADD COLUMN response_shape jsonb CHECK(response_shape IS NULL OR pg_column_size(response_shape)<=32768);

CREATE TABLE bb_model_execution_events (
 attempt_id text NOT NULL,
 event_seq integer NOT NULL CHECK(event_seq>0),
 owner_user_id text NOT NULL,
 project_id text NOT NULL,
 run_id text NOT NULL,
 job_id text NOT NULL,
 observed_at timestamptz NOT NULL,
 event_type text NOT NULL CHECK(event_type IN ('item.started','item.completed','progress','trace.summary')),
 item_id text NOT NULL,
 preceding_request_seq integer CHECK(preceding_request_seq>0),
 payload jsonb NOT NULL CHECK(pg_column_size(payload)<=8192),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(attempt_id,event_seq),
 FOREIGN KEY(owner_user_id,attempt_id) REFERENCES bb_model_call_attempts(owner_user_id,id),
 FOREIGN KEY(owner_user_id,project_id,run_id) REFERENCES bb_runs(owner_user_id,project_id,id),
 FOREIGN KEY(owner_user_id,job_id,run_id) REFERENCES bb_jobs(owner_user_id,id,run_id)
);
CREATE INDEX bb_model_execution_events_run_time ON bb_model_execution_events(run_id,observed_at,event_seq);
CREATE TRIGGER bb_model_execution_events_immutable BEFORE UPDATE OR DELETE ON bb_model_execution_events
 FOR EACH ROW EXECUTE FUNCTION bb_reject_snapshot_change();

ALTER TABLE bb_model_attempt_execution_configs ADD COLUMN execution_profile jsonb CHECK(execution_profile IS NULL OR pg_column_size(execution_profile)<=8192);
