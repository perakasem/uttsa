-- Retention purge (F-AUTH-13, F-AUTH-14, PRD §13.2).
--
-- Two categories, and only two:
--   * `prospect` accounts that never applied, 30 days after signup
--   * `rejected` applications, 14 days after the decision
--
-- `pending` applications are NEVER purged, at any age. A slow exec must not cost someone
-- their account — that rule is written into the WHERE clause below and must stay there.
--
-- Runs as `postgres` (SECURITY DEFINER, EXECUTE revoked from `app`): deleting an
-- auth.users row is not something a request handler may do, and the app role must not be
-- able to reach this even by accident.

BEGIN;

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
        'pg_cron'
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

-- Not for the app role, not for anyone else who happens to connect.
REVOKE ALL ON FUNCTION public.purge_expired_accounts() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.purge_expired_accounts() FROM app;

--------------------------------------------------------------------------------------
-- Schedule. pg_cron runs as the database superuser, not as `app` (F-AUTH-14).
--------------------------------------------------------------------------------------

CREATE EXTENSION IF NOT EXISTS pg_cron;

-- Named schedules upsert, so re-running this migration re-points rather than duplicates.
SELECT cron.schedule(
    'purge-expired-accounts',
    '30 3 * * *',
    $cron$SELECT public.purge_expired_accounts()$cron$
);

--------------------------------------------------------------------------------------
-- Idempotency keys are a short-lived retry window, not a record (NFR-REL-01). Without a
-- sweep the table grows forever and a key reused much later would replay a stale response.
--------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.sweep_idempotency_keys(ttl interval DEFAULT interval '24 hours')
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    swept integer;
BEGIN
    DELETE FROM public.idempotency_key WHERE created_at < now() - ttl;
    GET DIAGNOSTICS swept = ROW_COUNT;
    RETURN swept;
END $$;

REVOKE ALL ON FUNCTION public.sweep_idempotency_keys(interval) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.sweep_idempotency_keys(interval) FROM app;

SELECT cron.schedule(
    'sweep-idempotency-keys',
    '15 * * * *',
    $cron$SELECT public.sweep_idempotency_keys()$cron$
);

COMMIT;
