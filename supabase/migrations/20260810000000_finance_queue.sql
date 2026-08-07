-- Chunk 5: finance verification queue (F-PAY-05..09, F-PAY-11, F-AUD-01..03).
--
-- Chunk 4 got an order as far as `pending_verification` and stopped. The order holds its
-- seats indefinitely (a null `hold_expires_at`, and nothing else), carries an opaque
-- `image_ref` pointing at a bucket that does not exist, and has no path out: nothing in the
-- repo writes `order_status = 'rejected'`, and `payment_verification` — created in chunk 0
-- — has never had a row inserted into it.
--
-- Four schema changes close that, and no more. The tables the queue needs are already here.
--
--   1. the private bucket        — F-PAY-11
--   2. two notification stamps   — F-PAY-08, so a nudge fires once rather than every run
--   3. a queue index             — F-PAY-06
--   4. the audit source vocabulary — F-AUD-02, which the code has never actually used
--
-- What this migration deliberately does NOT add:
--
--   * A `refund` table. F-PAY-10 is chunk 5b (see docs/plan.md). Rejecting an order that
--     was never confirmed takes no money and spends no points, so the reject path needs
--     none of it.
--   * A new order status for "the officer asked for a better screenshot". `payment_decision`
--     already carries 'proof_requested', and the order must stay in `pending_verification`:
--     sending it back to `awaiting_payment` would re-arm `hold_expires_at` and expire the
--     seats of somebody who has already paid.
--   * A storage RLS policy. Its absence is the control — see below.

BEGIN;

--------------------------------------------------------------------------------------
-- 1. The private proof bucket (F-PAY-11, PRD §13.2)
--
-- **No policy on storage.objects for this bucket, deliberately.** `storage.objects` has RLS
-- enabled and denies by default, so declaring nothing means `anon` and `authenticated` can
-- neither read nor write these objects under any circumstances. That is exactly F-PAY-11's
-- "readable by Finance + Admin only (not all Execs)": the only way in is a signed URL that
-- api/storage.py mints *after* FastAPI has checked the caller's role. A policy here would
-- move that decision to a place where the role is not known.
--
-- The mime and size limits are the second half of the direct-upload design: the browser PUTs
-- straight to Storage, so this is where the bytes are actually constrained. The route's own
-- check on the uploaded object is the first half, not a substitute.
--------------------------------------------------------------------------------------

INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
    'payment-proofs',
    'payment-proofs',
    false,
    10485760,  -- 10 MiB; a phone screenshot is ~2
    ARRAY['image/jpeg', 'image/png', 'image/webp', 'application/pdf']
)
ON CONFLICT (id) DO NOTHING;

--------------------------------------------------------------------------------------
-- 2. Notification stamps (F-PAY-08)
--
-- The digest is stateless — it lists whatever is pending each time it runs. The other two
-- notifications are not: "immediate notification for any urgent order" and "daily escalation
-- to Admin for anything older than 36h" both mean *once*, and a job with no memory would
-- re-send on every tick until the officer acted. These two columns are that memory.
--
-- Written after the send, never before, so an email outage means a retry rather than a
-- silent loss — the same ordering api/jobs.py already uses for `notified_at`.
--------------------------------------------------------------------------------------

ALTER TABLE "order"
    ADD COLUMN urgent_notified_at timestamptz,
    ADD COLUMN escalated_at       timestamptz;

--------------------------------------------------------------------------------------
-- 3. The queue index (F-PAY-06)
--
-- The queue sorts by *event start*, ascending — the event tomorrow outranks the one
-- submitted first. There is no `order.event_id` to index (chunk 4's header explains why:
-- the duplicate column would be precisely the one finance sorts by), so the sort key comes
-- from a join through `ticket.event_id`, which is always available because a ticket row
-- exists from hold time.
--
-- What this index does is find the queue at all. `pending_verification` is a small, slow
-- moving slice of a table that will be mostly terminal rows, and the 36h escalation sweep
-- reads the same slice ordered by age.
--------------------------------------------------------------------------------------

CREATE INDEX order_pending_verification_idx
    ON "order" (created_at)
    WHERE status = 'pending_verification';

--------------------------------------------------------------------------------------
-- 4. The audit source vocabulary (F-AUD-02)
--
-- F-AUD-02 names a closed set — portal | pos | system | cli — and the code has never used
-- it: api/audit.py defaulted to 'api' and the purge function writes 'pg_cron'. The chunk 5
-- gate is "audit entries carry actor, before, after, source", which is not a checkable
-- property while the column is free text with three spellings for two concepts.
--
-- NOT VALID is not laziness. Rows already exist carrying 'api' and 'pg_cron', and audit_log
-- is append-only at three layers — trigger, revoked grants, INSERT-only policy — so nobody,
-- including the superuser running this migration, can repair or remove them. A validating
-- constraint could therefore never be added at all. NOT VALID binds every future row, which
-- is the entire requirement; the historical rows stay exactly as they were written, which is
-- what an append-only log is for.
--------------------------------------------------------------------------------------

ALTER TABLE audit_log
    ADD CONSTRAINT audit_log_source_vocabulary
    CHECK (source IN ('portal', 'pos', 'system', 'cli'))
    NOT VALID;

-- The purge runs under pg_cron and writes its own audit row, so it has to speak the
-- vocabulary too — otherwise the constraint above breaks the nightly job. Replaced verbatim
-- apart from that one literal; 'pg_cron' was naming the scheduler, and F-AUD-02's word for
-- "not a human" is 'system'.
CREATE OR REPLACE FUNCTION public.purge_expired_accounts()
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, auth, pg_temp
AS $$
DECLARE
    doomed uuid[];
    purged integer;
BEGIN
    SELECT coalesce(array_agg(u.id), '{}')
      INTO doomed
      FROM public.users u
      LEFT JOIN public.membership_application a ON a.user_id = u.id
     WHERE
        -- (a) A prospect who never applied. Privileged accounts are excluded: an exec or
        -- finance officer provisioned by invite has no application and never will.
        (
            a.id IS NULL
            AND u.created_at < now() - interval '30 days'
            AND NOT (
                u.roles && ARRAY['member', 'exec', 'finance_officer', 'admin']::user_role[]
            )
        )
        -- (b) A rejected application, 14 days after the decision.
        OR (
            a.status = 'rejected'
            AND a.decided_at IS NOT NULL
            AND a.decided_at < now() - interval '14 days'
        );

    -- Belt to the WHERE clause's braces. `pending` is never purged, however old.
    -- If this ever raises, the query above is wrong — do not relax the assertion.
    IF EXISTS (
        SELECT 1 FROM public.membership_application
         WHERE user_id = ANY(doomed) AND status = 'pending'
    ) THEN
        RAISE EXCEPTION 'purge selected a pending application; refusing to run';
    END IF;

    purged := coalesce(array_length(doomed, 1), 0);
    IF purged = 0 THEN
        RETURN 0;
    END IF;

    -- The audit entry carries a bare uuid and outlives the account (§13.3). Written
    -- before the delete so the actor_id it references is still meaningful to a human
    -- reading audit_actor — which is itself purged on its own 3-year schedule.
    INSERT INTO public.audit_log (actor_id, action, entity_type, entity_id, before, source)
    SELECT
        '00000000-0000-0000-0000-000000000001'::uuid,  -- api.audit.SYSTEM_ACTOR_ID
        'account.purged',
        'users',
        u.id,
        jsonb_build_object(
            'reason',
            CASE WHEN a.id IS NULL THEN 'prospect_30d' ELSE 'rejected_14d' END
        ),
        'system'
      FROM public.users u
      LEFT JOIN public.membership_application a ON a.user_id = u.id
     WHERE u.id = ANY(doomed);

    -- auth.users first: public.users deliberately carries no FK to it, so neither
    -- cascades into the other and both must be named. membership_application, member,
    -- and role_invite cascade from public.users.
    DELETE FROM auth.users WHERE id = ANY(doomed);
    DELETE FROM public.users WHERE id = ANY(doomed);

    RETURN purged;
END $$;

REVOKE ALL ON FUNCTION public.purge_expired_accounts() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.purge_expired_accounts() FROM app;

COMMIT;
