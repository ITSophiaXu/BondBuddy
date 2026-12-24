-- Full-document conversion is a separate wallet resource, never a fake project/run.
-- Accepted historical conversions keep their original free terms.
ALTER TABLE bb_pdf_word_jobs ADD COLUMN billing_required boolean NOT NULL DEFAULT false;
ALTER TABLE bb_pdf_word_jobs ALTER COLUMN billing_required SET DEFAULT true;
ALTER TABLE bb_pdf_word_jobs ADD COLUMN cancel_requested boolean NOT NULL DEFAULT false;
ALTER TABLE bb_pdf_word_jobs ADD COLUMN output_verified_at timestamptz;
CREATE TABLE bb_pdf_word_quotes(
 id text PRIMARY KEY,owner_user_id text NOT NULL REFERENCES bb_users(id),conversion_id text NOT NULL,
 source_sha256 char(64) NOT NULL,conversion_version text NOT NULL,page_count integer NOT NULL CHECK(page_count BETWEEN 1 AND 1000),
 price_version text NOT NULL,unit_points integer NOT NULL CHECK(unit_points>0),points bigint NOT NULL CHECK(points>0),
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(owner_user_id,id),UNIQUE(owner_user_id,conversion_id),UNIQUE(owner_user_id,conversion_id,id),
 CHECK(points=page_count::bigint*unit_points)
);
CREATE TRIGGER bb_pdf_word_quotes_immutable BEFORE UPDATE OR DELETE ON bb_pdf_word_quotes FOR EACH ROW EXECUTE FUNCTION bb_credit_immutable();
ALTER TABLE bb_credit_reservations ALTER COLUMN run_id DROP NOT NULL;
ALTER TABLE bb_credit_reservations ADD COLUMN pdf_word_id text UNIQUE;
ALTER TABLE bb_credit_reservations DROP CONSTRAINT bb_credit_reservations_billing_policy_check;
ALTER TABLE bb_credit_reservations ADD CHECK(billing_policy IN ('on_delivery','authoring_progress_v1','authoring_balance_v2','llm_usage_markup_v1','pdf_word_pages_v1'));
ALTER TABLE bb_credit_reservations ADD CHECK((run_id IS NOT NULL AND pdf_word_id IS NULL AND billing_policy<>'pdf_word_pages_v1') OR (run_id IS NULL AND pdf_word_id IS NOT NULL AND billing_policy='pdf_word_pages_v1'));
ALTER TABLE bb_credit_reservations ADD FOREIGN KEY(owner_user_id,pdf_word_id,quote_id) REFERENCES bb_pdf_word_quotes(owner_user_id,conversion_id,id);
-- Reuse the existing independently approved quality-return workflow per delivered page.
ALTER TABLE bb_task_refund_units ALTER COLUMN run_id DROP NOT NULL;
ALTER TABLE bb_task_refund_units ADD COLUMN pdf_word_id text;
ALTER TABLE bb_task_refund_units ADD CHECK(num_nonnulls(run_id,pdf_word_id)=1);
ALTER TABLE bb_task_refund_units ADD FOREIGN KEY(owner_user_id,pdf_word_id) REFERENCES bb_pdf_word_quotes(owner_user_id,conversion_id);
ALTER TABLE bb_task_refund_units DROP CONSTRAINT bb_task_refund_units_evidence_kind_check;
ALTER TABLE bb_task_refund_units ADD CHECK(evidence_kind IN ('automatic_scope','priced_scope','legacy_scope','legacy_task','pdf_word_page'));
ALTER TABLE bb_task_refund_requests ALTER COLUMN run_id DROP NOT NULL;
ALTER TABLE bb_task_refund_requests ADD COLUMN pdf_word_id text;
ALTER TABLE bb_task_refund_requests ADD CHECK(num_nonnulls(run_id,pdf_word_id)=1);
ALTER TABLE bb_task_refund_requests ADD FOREIGN KEY(owner_user_id,pdf_word_id) REFERENCES bb_pdf_word_quotes(owner_user_id,conversion_id);
-- Remember reused request identities, including project-upload provenance.
CREATE TABLE bb_pdf_word_creation_requests(
 owner_user_id text NOT NULL,request_id text NOT NULL,conversion_id text NOT NULL,
 source_sha256 char(64) NOT NULL,source_bytes bigint NOT NULL,filename text NOT NULL,project_id text,source_upload_id text,role text,
 PRIMARY KEY(owner_user_id,request_id),UNIQUE(owner_user_id,source_upload_id),
 FOREIGN KEY(owner_user_id,conversion_id) REFERENCES bb_pdf_word_jobs(owner_user_id,id) ON DELETE CASCADE
);
INSERT INTO bb_pdf_word_creation_requests SELECT owner_user_id,request_id,id,source_sha256,source_bytes,filename,project_id,source_upload_id,role FROM bb_pdf_word_jobs;

CREATE FUNCTION bb_pdf_word_finalize_credits() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r bb_credit_reservations%ROWTYPE;q bb_pdf_word_quotes%ROWTYPE;a record;l bb_credit_lots%ROWTYPE;
 charged bigint:=0;left_charge bigint;take bigint;released bigint;compensation text;pg record;unit_id text;pos bigint:=0;lot_pos bigint;part bigint;
BEGIN
 IF OLD.state=NEW.state OR NEW.state NOT IN ('completed','partial','uncertain','failed','cancelled') THEN RETURN NEW; END IF;
 SELECT * INTO r FROM bb_credit_reservations WHERE owner_user_id=NEW.owner_user_id AND pdf_word_id=NEW.id;
 IF NOT FOUND THEN
  IF NEW.billing_required AND OLD.state IN ('queued','processing') THEN RAISE EXCEPTION 'Conversion reservation required';END IF;
  RETURN NEW;
 END IF;
 PERFORM bb_assert_wallet_writable(NEW.owner_user_id);
 PERFORM 1 FROM bb_credit_accounts WHERE owner_user_id=NEW.owner_user_id FOR UPDATE;
 SELECT * INTO STRICT r FROM bb_credit_reservations WHERE id=r.id FOR UPDATE;
 IF r.state<>'held' THEN RAISE EXCEPTION 'Conversion already finalized';END IF;
 SELECT * INTO STRICT q FROM bb_pdf_word_quotes WHERE owner_user_id=r.owner_user_id AND id=r.quote_id;
 IF q.source_sha256<>NEW.source_sha256 OR q.conversion_version<>NEW.version OR q.points<>r.points THEN RAISE EXCEPTION 'Conversion quote mismatch';END IF;
 IF NEW.output_key IS NOT NULL AND NEW.output_verified_at IS NOT NULL AND NEW.output_bytes>0 AND NEW.output_sha256 ~ '^[a-f0-9]{64}$'
  AND NEW.state IN ('completed','partial','uncertain','cancelled') AND NEW.expires_at>now()
  AND EXISTS(SELECT 1 FROM bb_users WHERE id=NEW.owner_user_id AND status='active') THEN
  SELECT count(*)*q.unit_points INTO charged FROM bb_pdf_word_pages WHERE owner_user_id=NEW.owner_user_id AND conversion_id=NEW.id
   AND state='completed' AND result_key IS NOT NULL AND result_sha256 IS NOT NULL;
  IF charged<>NEW.completed_pages::bigint*q.unit_points OR charged>r.points OR NEW.page_count<>q.page_count THEN RAISE EXCEPTION 'Delivered page evidence mismatch';END IF;
 END IF;
 left_charge:=charged;
 FOR a IN SELECT x.* FROM bb_credit_allocations x JOIN bb_credit_lots lot ON lot.id=x.lot_id WHERE x.reservation_id=r.id
  ORDER BY CASE WHEN lot.source='purchase' THEN 1 ELSE 0 END,lot.expires_at ASC NULLS LAST,lot.created_at,lot.id LOOP
  SELECT * INTO STRICT l FROM bb_credit_lots WHERE id=a.lot_id AND owner_user_id=r.owner_user_id FOR UPDATE;
  take:=LEAST(a.points,left_charge);left_charge:=left_charge-take;released:=a.points-take;
  UPDATE bb_credit_lots SET frozen=frozen-a.points,remaining=remaining-take WHERE id=l.id;
  UPDATE bb_credit_allocations SET charged_points=take WHERE reservation_id=r.id AND lot_id=l.id;
  IF released>0 AND l.expires_at<=now() AND NOT NEW.cancel_requested THEN
   UPDATE bb_credit_lots SET remaining=remaining-released WHERE id=l.id;
   compensation:='failure:'||r.id||':'||l.id;
   INSERT INTO bb_credit_lots(id,owner_user_id,source,source_key,original_points,remaining,expires_at)
    VALUES(compensation,r.owner_user_id,'failure_compensation',compensation,released,released,now()+interval '7 days');
   INSERT INTO bb_credit_events(id,owner_user_id,event_key,kind,points,reservation_id,lot_id,run_id,actor,reason)
    VALUES(compensation,r.owner_user_id,compensation,'grant',released,r.id,compensation,NEW.id,'system','pdf_word_expired_release');
  END IF;
 END LOOP;
 IF left_charge<>0 THEN RAISE EXCEPTION 'Incomplete original conversion allocations';END IF;
 UPDATE bb_credit_reservations SET state=CASE WHEN charged>0 THEN 'settled' ELSE 'released' END,charged_points=charged,finalized_at=now() WHERE id=r.id;
 IF charged>0 THEN
  INSERT INTO bb_credit_events(id,owner_user_id,event_key,kind,points,reservation_id,run_id,actor,reason)
   VALUES('pdf-settle:'||r.id,r.owner_user_id,'pdf-settle:'||r.id,'settle',charged,r.id,NEW.id,'system','pdf_word_delivered_pages');
 END IF;
 IF charged<r.points THEN
  INSERT INTO bb_credit_events(id,owner_user_id,event_key,kind,points,reservation_id,run_id,actor,reason)
   VALUES('pdf-release:'||r.id,r.owner_user_id,'pdf-release:'||r.id,'release',r.points-charged,r.id,NEW.id,'system','pdf_word_undelivered_pages');
 END IF;
 IF charged>0 THEN
  FOR pg IN SELECT page,result_sha256 FROM bb_pdf_word_pages WHERE owner_user_id=NEW.owner_user_id AND conversion_id=NEW.id AND state='completed' ORDER BY page LOOP
   unit_id:='pdf-page-'||pg.page;
   INSERT INTO bb_task_refund_units(owner_user_id,reservation_id,item_id,run_id,pdf_word_id,ordinal,source_item_key,label,points,evidence_kind,evidence)
    VALUES(r.owner_user_id,r.id,unit_id,NULL,NEW.id,pg.page,'page-'||pg.page,'原PDF第'||pg.page||'页',q.unit_points,'pdf_word_page',
     jsonb_build_object('conversion_id',NEW.id,'source_sha256',q.source_sha256,'result_sha256',pg.result_sha256,'output_sha256',NEW.output_sha256,'quote_id',q.id));
   lot_pos:=0;
   FOR a IN SELECT x.* FROM bb_credit_allocations x JOIN bb_credit_lots lot ON lot.id=x.lot_id WHERE x.reservation_id=r.id
    ORDER BY CASE WHEN lot.source='purchase' THEN 1 ELSE 0 END,lot.expires_at ASC NULLS LAST,lot.created_at,lot.id LOOP
    part:=GREATEST(0,LEAST(pos+q.unit_points,lot_pos+a.charged_points)-GREATEST(pos,lot_pos));
    IF part>0 THEN INSERT INTO bb_task_refund_unit_slices VALUES(r.id,unit_id,a.lot_id,part);END IF;
    lot_pos:=lot_pos+a.charged_points;
   END LOOP;
   pos:=pos+q.unit_points;
  END LOOP;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER bb_pdf_word_credit_finalize AFTER UPDATE OF state ON bb_pdf_word_jobs FOR EACH ROW EXECUTE FUNCTION bb_pdf_word_finalize_credits();

DO $$ DECLARE definition text;marker text := $marker$'failure:'||NEW.reservation_id||':'||NEW.origin_lot_id$marker$;BEGIN
 SELECT pg_get_functiondef('bb_task_refund_credit_guard()'::regprocedure) INTO definition;
 IF strpos(definition,marker)=0 THEN RAISE EXCEPTION 'Refund compensation anchor changed';END IF;
 EXECUTE replace(definition,marker,'CASE WHEN EXISTS(SELECT 1 FROM bb_credit_reservations WHERE id=NEW.reservation_id AND billing_policy=''pdf_word_pages_v1'') THEN NULL ELSE '||marker||' END');
END $$;

DO $$ DECLARE definition text;marker text := $marker$THEN RAISE EXCEPTION 'Owned immutable quote required'$marker$;BEGIN
 SELECT pg_get_functiondef('bb_credit_reservation_quote_guard()'::regprocedure) INTO definition;
 IF strpos(definition,marker)=0 THEN RAISE EXCEPTION 'Conversion quote guard anchor changed';END IF;
 EXECUTE replace(definition,marker,$guard$AND NOT EXISTS(
 SELECT 1 FROM bb_pdf_word_quotes q JOIN bb_pdf_word_jobs j ON j.owner_user_id=q.owner_user_id AND j.id=q.conversion_id
 WHERE q.owner_user_id=NEW.owner_user_id AND q.id=NEW.quote_id AND q.conversion_id=NEW.pdf_word_id AND NEW.run_id IS NULL
 AND NEW.billing_policy='pdf_word_pages_v1' AND q.points=NEW.points AND j.billing_required AND j.state='ready'
 AND q.source_sha256=j.source_sha256 AND q.conversion_version=j.version AND q.page_count=j.page_count)
 THEN RAISE EXCEPTION 'Owned immutable quote required'$guard$);
END $$;
