-- New tasks: integrity 22,738/round; prepared QA 12,000/task. Historical rows keep their terms.
ALTER TABLE bb_integrity_quotes DROP CONSTRAINT bb_integrity_quote_price_terms;
ALTER TABLE bb_integrity_quotes ADD CONSTRAINT bb_integrity_quote_price_terms CHECK(
 (scope_quote_id IS NULL AND ((price_version='integrity-round-5000-v1' AND points=5000) OR (price_version='integrity-round-22738-v1' AND points=22738))) OR
 (scope_quote_id IS NOT NULL AND bb_is_outcome_price_version(price_version) AND points>0));
ALTER TABLE bb_project_qa_quotes DROP CONSTRAINT bb_project_qa_price_terms;
ALTER TABLE bb_project_qa_quotes ADD CONSTRAINT bb_project_qa_price_terms CHECK(
 (price_version='project-qa-question-60-v1' AND unit_points=60 AND points=question_count*unit_points) OR
 (price_version='project-qa-list-12000-v1' AND question_count=0 AND unit_points=12000 AND points=12000 AND scope_quote_id IS NULL) OR
 (price_version='project-qa-task-12000-v1' AND question_count BETWEEN 1 AND 200 AND unit_points=12000 AND points=12000 AND scope_quote_id IS NULL) OR
 (bb_is_outcome_price_version(price_version) AND points>=0 AND unit_points>=0 AND (points=0 OR scope_quote_id IS NOT NULL)));
