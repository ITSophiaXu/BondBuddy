-- A lost HTTP response can be replayed without creating another immutable input.
ALTER TABLE bb_input_revisions ADD COLUMN lock_request_id text;
ALTER TABLE bb_input_revisions ADD COLUMN lock_request_hash char(64);
ALTER TABLE bb_input_revisions ADD CONSTRAINT bb_input_revision_request_pair
  CHECK ((lock_request_id IS NULL) = (lock_request_hash IS NULL));
CREATE UNIQUE INDEX bb_input_revision_request_once
  ON bb_input_revisions(owner_user_id,project_id,lock_request_id)
  WHERE lock_request_id IS NOT NULL;
