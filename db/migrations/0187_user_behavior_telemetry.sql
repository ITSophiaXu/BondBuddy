-- Browser intent is separate from task evidence, billing and business-success logs.
CREATE TABLE bb_user_behavior_events (
 event_id text PRIMARY KEY,
 owner_user_id text REFERENCES bb_users(id) ON DELETE CASCADE,
 session_hash char(64) NOT NULL,
 sequence integer NOT NULL CHECK(sequence>0),
 kind text NOT NULL CHECK(kind IN ('page_view','click','submit','change','disabled_click')),
 page text NOT NULL,feature text NOT NULL,control_id text NOT NULL,choice_id text,
 availability text NOT NULL CHECK(availability IN ('available','coming_soon','disabled')),
 frontend_version text NOT NULL,client_time timestamptz NOT NULL,
 received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX bb_user_behavior_time ON bb_user_behavior_events(received_at DESC,event_id DESC);
CREATE INDEX bb_user_behavior_owner ON bb_user_behavior_events(owner_user_id,received_at DESC,event_id DESC);
CREATE INDEX bb_user_behavior_feature ON bb_user_behavior_events(feature,availability,received_at DESC);
CREATE INDEX bb_user_behavior_session ON bb_user_behavior_events(session_hash,received_at DESC);
CREATE TABLE bb_user_behavior_rate (
 source_hash char(64) NOT NULL,window_start timestamptz NOT NULL,event_count integer NOT NULL,
 PRIMARY KEY(source_hash,window_start)
);
CREATE TABLE bb_user_behavior_receipts (
 batch_hash char(64) PRIMARY KEY,owner_user_id text REFERENCES bb_users(id) ON DELETE CASCADE,
 session_hash char(64) NOT NULL,dropped_events integer NOT NULL CHECK(dropped_events>=0),
 received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX bb_user_behavior_receipts_time ON bb_user_behavior_receipts(received_at);
