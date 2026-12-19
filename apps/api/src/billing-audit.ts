import type {Pool,PoolClient} from 'pg';
import {transaction} from './data.js';
import {auditSubscriptionChanges} from './billing-change-audit.js';

/** One authoritative invariant query set. Call with a stable snapshot, or after
 * acquiring the relevant exclusive safety lock in READ COMMITTED. Held tasks
 * are observations and never make an otherwise consistent wallet fail. */
export async function auditCreditClient(c:PoolClient,owner?:string){
    const lotDrift=(await c.query(`WITH allocations AS (
      SELECT a.*,r.state,r.billing_policy,EXISTS(SELECT 1 FROM bb_credit_lots compensation
        WHERE compensation.source_key='failure:'||r.id||':'||a.lot_id AND compensation.owner_user_id=r.owner_user_id) AS compensated
      FROM bb_credit_allocations a JOIN bb_credit_reservations r ON r.id=a.reservation_id), refunds AS (
      SELECT a.lot_id,COALESCE(sum(a.points) FILTER(WHERE r.state IN ('requested','processing')),0) held,
        COALESCE(sum(a.points) FILTER(WHERE r.state='succeeded'),0) refunded FROM bb_payment_refund_allocations a
        JOIN bb_payment_refunds r ON r.id=a.refund_id GROUP BY a.lot_id), changes AS (
      SELECT a.lot_id,COALESCE(sum(a.points) FILTER(WHERE ch.state='held'),0) held,
        COALESCE(sum(a.points) FILTER(WHERE ch.state IN ('applied','refunded')),0) transferred
      FROM bb_subscription_change_allocations a JOIN bb_subscription_changes ch ON ch.id=a.change_id GROUP BY a.lot_id)
      SELECT l.id,l.owner_user_id,l.remaining::text,l.frozen::text,
        (COALESCE(sum(CASE WHEN a.state<>'held' OR a.billing_policy='authoring_balance_v2' THEN 0 WHEN a.billing_policy='llm_usage_markup_v1' THEN a.points-COALESCE(a.charged_points,0) ELSE a.points END),0)+COALESCE(refunds.held,0)+COALESCE(changes.held,0))::text AS expected_frozen,
        (l.original_points-COALESCE(sum(CASE WHEN a.compensated THEN a.points ELSE COALESCE(a.charged_points,CASE WHEN a.state='settled' THEN a.points ELSE 0 END) END),0)-COALESCE(refunds.refunded,0)-COALESCE(changes.transferred,0))::text AS expected_remaining
      FROM bb_credit_lots l LEFT JOIN allocations a ON a.lot_id=l.id LEFT JOIN refunds ON refunds.lot_id=l.id LEFT JOIN changes ON changes.lot_id=l.id
      WHERE ($1::text IS NULL OR l.owner_user_id=$1)
      GROUP BY l.id,refunds.held,refunds.refunded,changes.held,changes.transferred HAVING l.frozen<>COALESCE(sum(CASE WHEN a.state<>'held' OR a.billing_policy='authoring_balance_v2' THEN 0 WHEN a.billing_policy='llm_usage_markup_v1' THEN a.points-COALESCE(a.charged_points,0) ELSE a.points END),0)+COALESCE(refunds.held,0)+COALESCE(changes.held,0)
      OR l.remaining<>l.original_points-COALESCE(sum(CASE WHEN a.compensated THEN a.points ELSE COALESCE(a.charged_points,CASE WHEN a.state='settled' THEN a.points ELSE 0 END) END),0)-COALESCE(refunds.refunded,0)-COALESCE(changes.transferred,0)`,[owner??null])).rows;
    const reservationDrift=(await c.query(`SELECT r.id,r.owner_user_id,r.run_id,r.state,r.points::text FROM bb_credit_reservations r
      JOIN bb_runs run ON run.id=r.run_id JOIN bb_credit_quotes q ON q.id=r.quote_id
      WHERE r.billing_policy<>'llm_usage_markup_v1' AND ($1::text IS NULL OR r.owner_user_id=$1) AND (r.points<>q.points OR r.owner_user_id<>run.owner_user_id OR run.reservation_id IS DISTINCT FROM r.id
      OR (r.billing_policy<>'authoring_balance_v2' AND (r.points<>(SELECT COALESCE(sum(points),0) FROM bb_credit_allocations WHERE reservation_id=r.id)
      OR NOT EXISTS(SELECT 1 FROM bb_credit_events e WHERE e.reservation_id=r.id AND e.kind='reserve' AND e.points=r.points)
      OR (r.state<>'held' AND (r.points<>(SELECT COALESCE(sum(e.points),0) FROM bb_credit_events e WHERE e.reservation_id=r.id AND e.kind IN ('settle','release')) OR COALESCE(r.charged_points,CASE WHEN r.state='settled' THEN r.points ELSE 0 END)<>(SELECT COALESCE(sum(e.points),0) FROM bb_credit_events e WHERE e.reservation_id=r.id AND e.kind='settle')))))
      OR (r.billing_policy='authoring_balance_v2' AND (
        COALESCE(r.charged_points,0)<>(SELECT COALESCE(sum(points),0) FROM bb_credit_allocations WHERE reservation_id=r.id)
        OR COALESCE(r.charged_points,0)<>(SELECT COALESCE(sum(points),0) FROM bb_credit_events WHERE reservation_id=r.id AND kind='settle')
        OR EXISTS(SELECT 1 FROM bb_credit_events WHERE reservation_id=r.id AND kind IN ('reserve','release')))))`,[owner??null])).rows;
    // Usage cap is a commercial maximum, not a frozen allocation. Cross-check
    // the independent request, allocation, gross-debit and append-only event views.
    reservationDrift.push(...(await c.query(`SELECT r.id,r.owner_user_id,r.run_id,r.state,r.points::text
      FROM bb_credit_reservations r LEFT JOIN bb_runs run ON run.id=r.run_id
      LEFT JOIN bb_credit_quotes q ON q.id=r.quote_id
      LEFT JOIN bb_project_qa_quotes qa ON qa.id=r.quote_id
      CROSS JOIN LATERAL (SELECT COALESCE(sum(points-COALESCE(charged_points,0)),0) held,
        COALESCE(sum(charged_points),0) charged FROM bb_credit_allocations WHERE reservation_id=r.id) a
      CROSS JOIN LATERAL (SELECT COALESCE(sum(held_points) FILTER(WHERE state='prepared'),0) held,
        COALESCE(sum(billed_cost_units),0) billed FROM bb_usage_request_billing WHERE reservation_id=r.id) requests
      CROSS JOIN LATERAL (SELECT COALESCE(sum(points) FILTER(WHERE kind='reserve'),0) reserved,
        COALESCE(sum(points) FILTER(WHERE kind='settle'),0) charged,
        COALESCE(sum(points) FILTER(WHERE kind='release'),0) released,
        COALESCE(sum(points) FILTER(WHERE kind='correction'),0) refunded FROM bb_credit_events WHERE reservation_id=r.id) e
      WHERE r.billing_policy='llm_usage_markup_v1' AND ($1::text IS NULL OR r.owner_user_id=$1) AND (
        num_nonnulls(q.id,qa.id)<>1 OR r.owner_user_id IS DISTINCT FROM run.owner_user_id OR run.reservation_id IS DISTINCT FROM r.id
        OR CASE WHEN r.usage_snapshot->'cap_points'='null'::jsonb THEN r.points<>0 OR r.usage_snapshot->'budget_points' IS DISTINCT FROM 'null'::jsonb
          ELSE r.points::text IS DISTINCT FROM r.usage_snapshot->>'cap_points' OR r.points>COALESCE(q.points,qa.points) END
        OR q.id IS NOT NULL AND (q.owner_user_id<>r.owner_user_id OR q.project_id<>run.project_id OR q.input_revision<>run.input_revision OR q.input_hash<>run.input_hash)
        OR qa.id IS NOT NULL AND (qa.owner_user_id<>r.owner_user_id OR qa.run_id<>r.run_id OR qa.input_hash<>run.input_hash)
        OR COALESCE(r.charged_points,0)<>a.charged OR COALESCE(r.charged_points,0)<>e.charged
        OR r.usage_cost_units<>requests.billed OR r.usage_refunded_points<>e.refunded
        OR a.held<>requests.held OR e.reserved<>e.charged+e.released+requests.held
        OR (r.usage_snapshot->'cap_points'<>'null'::jsonb AND COALESCE(r.charged_points,0)>r.points) OR r.usage_refunded_points>COALESCE(r.charged_points,0)
        OR r.state<>'held' AND (requests.held<>0 OR a.held<>0)
        OR r.state='held' AND r.usage_refunded_points<>0
        OR r.state='settled' AND r.usage_refunded_points<>0
        OR r.state='released' AND r.usage_refunded_points<>COALESCE(r.charged_points,0)
        OR EXISTS(SELECT 1 FROM bb_usage_request_billing WHERE reservation_id=r.id AND state<>'prepared' AND held_points<>0)
      )`,[owner??null])).rows);
    reservationDrift.push(...(await c.query(`SELECT r.id,r.owner_user_id,r.pdf_word_id AS run_id,r.state,r.points::text FROM bb_credit_reservations r
      JOIN bb_pdf_word_quotes q ON q.owner_user_id=r.owner_user_id AND q.id=r.quote_id WHERE r.pdf_word_id IS NOT NULL AND ($1::text IS NULL OR r.owner_user_id=$1) AND (
       r.pdf_word_id<>q.conversion_id OR r.points<>q.points OR r.points<>(SELECT COALESCE(sum(points),0) FROM bb_credit_allocations WHERE reservation_id=r.id)
       OR NOT EXISTS(SELECT 1 FROM bb_credit_events WHERE reservation_id=r.id AND owner_user_id=r.owner_user_id AND kind='reserve' AND points=r.points)
       OR r.state<>'held' AND (r.points<>(SELECT COALESCE(sum(points),0) FROM bb_credit_events WHERE reservation_id=r.id AND kind IN ('settle','release'))
         OR r.charged_points<>(SELECT COALESCE(sum(points),0) FROM bb_credit_events WHERE reservation_id=r.id AND kind='settle')))` ,[owner??null])).rows);
    const paymentDrift=(await c.query(`SELECT o.id,o.owner_user_id,o.provider,o.merchant_id,o.state FROM bb_recharge_orders o LEFT JOIN bb_credit_lots l
      ON l.owner_user_id=o.owner_user_id AND l.source_key='recharge:'||o.id
      LEFT JOIN bb_subscription_periods sp ON sp.owner_user_id=o.owner_user_id AND sp.order_id=o.id
      WHERE ($1::text IS NULL OR o.owner_user_id=$1) AND ((o.state='paid' AND (l.id IS NULL OR l.original_points IS DISTINCT FROM CASE WHEN o.order_kind='subscription' THEN sp.monthly_points ELSE o.points END
        OR (o.order_kind='recharge' AND (l.source IS DISTINCT FROM 'purchase' OR l.expires_at IS NOT NULL))
        OR (o.order_kind='subscription' AND (sp.id IS NULL OR sp.status NOT IN ('active','superseded','refunded')
          OR sp.lot_id IS DISTINCT FROM l.id OR sp.points IS DISTINCT FROM o.points OR sp.amount_fen IS DISTINCT FROM o.amount_fen
          OR l.source IS DISTINCT FROM 'subscription' OR sp.credits_expires_at IS NULL
          OR l.expires_at IS DISTINCT FROM sp.credits_expires_at
          OR sp.billing_cycle='annual' AND (
           (SELECT count(*) FROM bb_subscription_credit_releases WHERE period_id=sp.id)<>12
           OR (SELECT sum(points) FROM bb_subscription_credit_releases WHERE period_id=sp.id)<>o.points
           OR (SELECT sum(amount_fen) FROM bb_subscription_credit_releases WHERE period_id=sp.id)<>o.amount_fen
           OR EXISTS(SELECT 1 FROM bb_subscription_credit_releases x LEFT JOIN bb_credit_lots issued ON issued.id=x.lot_id AND issued.owner_user_id=x.owner_user_id
            WHERE x.period_id=sp.id AND x.state='issued' AND (issued.id IS NULL OR issued.original_points<>x.points
             OR x.amount_fen IS DISTINCT FROM floor(sp.amount_fen::numeric*x.installment_index/12)-floor(sp.amount_fen::numeric*(x.installment_index-1)/12)
             OR issued.cash_basis_fen IS DISTINCT FROM CASE WHEN sp.funding_kind='mixed' THEN sp.consideration_numerator ELSE x.amount_fen END
             OR issued.cash_basis_points IS DISTINCT FROM CASE WHEN sp.funding_kind='mixed' THEN sp.consideration_denominator ELSE x.points END
             OR issued.cash_order_id IS DISTINCT FROM CASE WHEN sp.funding_kind='mixed' THEN NULL ELSE o.id END)))))))
      OR (o.state<>'paid' AND l.id IS NOT NULL))`,[owner??null])).rows;
    paymentDrift.push(...await auditSubscriptionChanges(c,owner));
    const refundDrift=(await c.query(`SELECT r.id,r.owner_user_id,r.provider,r.merchant_id,r.state FROM bb_payment_refunds r WHERE ($1::text IS NULL OR r.owner_user_id=$1) AND (
      r.credit_points<>(SELECT COALESCE(sum(a.points),0) FROM bb_payment_refund_allocations a WHERE a.refund_id=r.id)
      OR
      NOT EXISTS(SELECT 1 FROM bb_payment_refund_events e WHERE e.refund_id=r.id AND e.kind='requested' AND e.amount_fen=r.amount_fen)
      OR (r.dispatch_started_at IS NOT NULL AND NOT EXISTS(SELECT 1 FROM bb_payment_refund_events e WHERE e.refund_id=r.id AND e.kind='dispatch'))
      OR (r.state='succeeded' AND r.amount_fen<>(SELECT COALESCE(sum(e.cash_refunded_fen),0) FROM bb_payment_refund_events e WHERE e.refund_id=r.id))
      OR (r.state='failed' AND NOT EXISTS(SELECT 1 FROM bb_payment_refund_events e WHERE e.refund_id=r.id AND e.kind='failed'))
      OR (r.state<>'succeeded' AND EXISTS(SELECT 1 FROM bb_payment_refund_events e WHERE e.refund_id=r.id AND e.cash_refunded_fen<>0)))`,[owner??null])).rows;
    const heldTasks=(await c.query(`SELECT r.owner_user_id,r.run_id,r.points::text,run.state,run.stage,r.created_at FROM bb_credit_reservations r
      JOIN bb_runs run ON run.id=r.run_id WHERE ($1::text IS NULL OR r.owner_user_id=$1) AND r.state='held' AND r.created_at<now()-interval '24 hours'`,[owner??null])).rows;
    return {consistent:![lotDrift,reservationDrift,paymentDrift,refundDrift].some(v=>v.length),lotDrift,reservationDrift,paymentDrift,refundDrift,heldTasks};
}

export async function auditCredits(pool:Pool,owner?:string){
  return transaction(pool,async c=>{
    await c.query('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY');
    return auditCreditClient(c,owner);
  });
}
export type CreditAudit=Awaited<ReturnType<typeof auditCreditClient>>;
