-- Independent conversion sources never become project materials automatically.
CREATE TABLE bb_pdf_word_jobs (
 id text PRIMARY KEY, owner_user_id text NOT NULL REFERENCES bb_users(id),
 request_id text NOT NULL, project_id text, source_upload_id text, role text,
 filename text NOT NULL, source_key text NOT NULL UNIQUE, source_sha256 char(64) NOT NULL,
 source_bytes bigint NOT NULL CHECK(source_bytes BETWEEN 1 AND 104857600),
 state text NOT NULL DEFAULT 'uploading' CHECK(state IN ('uploading','ready','queued','processing','completed','partial','failed','uncertain','cancelled')),
 version text NOT NULL DEFAULT 'pdf-word-v1', page_count integer CHECK(page_count BETWEEN 1 AND 1000),
 completed_pages integer NOT NULL DEFAULT 0, failed_pages integer[] NOT NULL DEFAULT '{}',
 output_key text, output_sha256 char(64), output_bytes bigint, output_keys text[] NOT NULL DEFAULT '{}', error_code text,
 lease_token text, lease_until timestamptz, started_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL DEFAULT now()+interval '7 days',
 UNIQUE(owner_user_id,request_id), UNIQUE(owner_user_id,source_upload_id), UNIQUE(owner_user_id,id),
 CHECK(source_sha256 ~ '^[a-f0-9]{64}$'),
 CHECK(source_key LIKE ('users/'||owner_user_id||'/pdf-word/'||id||'/%')),
 CHECK(output_key IS NULL OR output_key LIKE ('users/'||owner_user_id||'/pdf-word/'||id||'/%')),
 CHECK((state='processing')=(lease_token IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE INDEX bb_pdf_word_queue ON bb_pdf_word_jobs(state,lease_until,created_at);
CREATE INDEX bb_pdf_word_owner ON bb_pdf_word_jobs(owner_user_id,created_at DESC);
CREATE TABLE bb_pdf_word_pages (
 owner_user_id text NOT NULL, conversion_id text NOT NULL, page integer NOT NULL CHECK(page BETWEEN 1 AND 1000),
 state text NOT NULL CHECK(state IN ('submitted','completed','failed','uncertain')),
 request_sha256 char(64) NOT NULL, receipt_key text, receipt_sha256 char(64),
 result_key text, result_sha256 char(64), error_code text,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(owner_user_id,conversion_id,page),
 FOREIGN KEY(owner_user_id,conversion_id) REFERENCES bb_pdf_word_jobs(owner_user_id,id) ON DELETE CASCADE
);
