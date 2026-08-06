-- Chunk 2: applications, the review queue, and membership (F-APP-01..09, F-MEM-01..05).
--
-- Four things the schema was missing before an application could become a membership:
--   1. version-stamped, separable consent on the application (F-PRV-02)
--   2. one application per account, in the schema rather than in a handler (F-APP-03)
--   3. a collision-free membership_id source, and a place to record that the expiry
--      notice already went out
--   4. card_token_use — the table that makes a member card QR single-use (F-MEM-02)
--
-- purge_expired_accounts() is deliberately NOT touched. The rejection tombstone is written
-- at rejection time by FastAPI, which holds APPLICATION_HISTORY_SALT; the salt does not
-- belong in database configuration, and a tombstone that depends on a nightly job having
-- run is a tombstone that goes missing the one time the job is broken.

BEGIN;

--------------------------------------------------------------------------------------
-- Consent (F-PRV-02). Marketing consent is separable from membership consent: a member
-- may join without agreeing to be marketed at, so the two carry their own timestamps.
--------------------------------------------------------------------------------------

ALTER TABLE membership_application
    ADD COLUMN consent_at            timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN marketing_opt_in      boolean     NOT NULL DEFAULT false,
    ADD COLUMN marketing_consent_at  timestamptz;

-- Constraint 1 already makes email unique. This makes the *account* unique too: the
-- submit handler reads the email off the authenticated users row rather than the request
-- body, so both indexes describe the same invariant from two directions and neither can
-- be dodged by editing a payload.
ALTER TABLE membership_application
    ADD CONSTRAINT membership_application_user_id_key UNIQUE (user_id);

-- The review queue resolves a prior rejection per row (F-APP-08).
CREATE INDEX application_history_email_hash_idx ON application_history (email_hash);

--------------------------------------------------------------------------------------
-- Membership (F-APP-05, F-MEM-05)
--------------------------------------------------------------------------------------

-- Stamped when the 14-day expiry notice is sent, so it is sent once (F-MEM-05).
ALTER TABLE member ADD COLUMN expiry_notice_sent_at timestamptz;

-- membership_id is minted from a sequence inside the approval transaction. Never
-- max(membership_id) + 1: two execs batch-approving at once would mint the same id, and
-- the unique index would fail the second one for no reason the exec can act on.
CREATE SEQUENCE membership_id_seq;
GRANT USAGE, SELECT ON SEQUENCE membership_id_seq TO app;
REVOKE ALL ON SEQUENCE membership_id_seq FROM anon, authenticated, service_role;

--------------------------------------------------------------------------------------
-- card_token_use (F-MEM-02, NFR-SEC-02)
--
-- A card token is signed and lives 5 minutes. That bounds a replay; it does not stop
-- one. This table is what stops one: verification consumes the token's jti, and the
-- second presentation of the same jti finds it taken. Rows are worthless after the
-- token they name has expired, so a sweep job clears them hourly.
--
-- The five things every new table needs (CLAUDE.md): ENABLE + FORCE RLS, GRANT to app,
-- a policy, and REVOKE from the three Supabase-default roles. app gets SELECT and INSERT
-- only — a consumed token must not be un-consumed, and DELETE belongs to the sweep.
--------------------------------------------------------------------------------------

CREATE TABLE card_token_use (
    jti         uuid PRIMARY KEY,
    member_id   uuid NOT NULL,
    verified_by uuid,
    used_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX card_token_use_used_at_idx ON card_token_use (used_at);

ALTER TABLE card_token_use ENABLE ROW LEVEL SECURITY;
ALTER TABLE card_token_use FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON card_token_use TO app;
CREATE POLICY app_read   ON card_token_use FOR SELECT TO app USING (true);
CREATE POLICY app_append ON card_token_use FOR INSERT TO app WITH CHECK (true);
REVOKE ALL ON card_token_use FROM anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public.sweep_card_token_uses(ttl interval DEFAULT interval '1 hour')
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    swept integer;
BEGIN
    DELETE FROM public.card_token_use WHERE used_at < now() - ttl;
    GET DIAGNOSTICS swept = ROW_COUNT;
    RETURN swept;
END $$;

REVOKE ALL ON FUNCTION public.sweep_card_token_uses(interval) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.sweep_card_token_uses(interval) FROM app;

SELECT cron.schedule(
    'sweep-card-token-uses',
    '20 * * * *',
    $cron$SELECT public.sweep_card_token_uses()$cron$
);

COMMIT;
