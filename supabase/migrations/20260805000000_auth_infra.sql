-- Chunk 1: the auth infrastructure the schema was waiting for.
--
--   1. `app_login` — the LOGIN, NOINHERIT role FastAPI authenticates as before becoming `app`.
--   2. RLS policies for `app`. Until now every table was deny-all with zero policies, so the
--      app role could not read a single row. `anon` and `authenticated` still get nothing:
--      a leaked publishable key remains worthless.
--   3. `idempotency_key` (NFR-REL-01).
--   4. `handle_new_user` — auth.users insert → public.users at role `prospect` (F-AUTH-02).

BEGIN;

--------------------------------------------------------------------------------------
-- app_login: the login path for `app` (which is NOLOGIN and stays that way)
--------------------------------------------------------------------------------------

-- Roles are cluster-level and survive `supabase db reset`, hence the guard — same pattern
-- as `app` in the init migration. No password here: a committed password is a leaked one.
-- scripts/bootstrap_local_db.sh sets it from .env; production sets it out of band.
DO $$
BEGIN
    CREATE ROLE app_login LOGIN NOINHERIT;
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

-- NOINHERIT is load-bearing: app_login holds no privilege until it explicitly becomes `app`,
-- so a missing role switch fails totally and immediately instead of quietly.
GRANT app TO app_login;

--------------------------------------------------------------------------------------
-- idempotency_key (NFR-REL-01) — every mutating endpoint is idempotent on a client key
--------------------------------------------------------------------------------------

CREATE TYPE idempotency_state AS ENUM ('in_flight', 'complete');

-- The stored response is the raw body plus its content type, not parsed JSON: a replay has
-- to reproduce the first response byte for byte, and "has no JSON body" (a 204, a redirect)
-- must still be replayable. Storing only jsonb makes a bodyless response look
-- unrecordable, which silently turns idempotency off exactly where it is load-bearing.
CREATE TABLE idempotency_key (
    user_id          uuid NOT NULL,
    key              text NOT NULL,
    endpoint         text NOT NULL,
    request_hash     text NOT NULL,
    state            idempotency_state NOT NULL DEFAULT 'in_flight',
    status_code      integer,
    response_body    text,
    response_headers jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);

CREATE INDEX idempotency_key_created_at_idx ON idempotency_key (created_at);

--------------------------------------------------------------------------------------
-- RLS policies. Every new table from here needs FOUR things in its own migration:
-- ENABLE + FORCE ROW LEVEL SECURITY, a GRANT to app, and a policy. The init migration's
-- loop only covered tables that existed then, and nothing catches a missed grant.
--------------------------------------------------------------------------------------

ALTER TABLE idempotency_key ENABLE ROW LEVEL SECURITY;
ALTER TABLE idempotency_key FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON idempotency_key TO app;

-- FastAPI is the authorization boundary (PRD §16): it verifies the JWT, resolves roles from
-- the users row, and checks them against the resource. These policies say "app may act";
-- they do not say "any caller may act". The GUC below travels with every transaction so
-- row-scoped policies can be tightened onto it later without re-plumbing the request path.
DO $$
DECLARE
    t text;
BEGIN
    FOR t IN
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
          AND tablename NOT IN ('audit_log', 'points_transaction')  -- append-only, below
    LOOP
        EXECUTE format(
            'CREATE POLICY app_rw ON public.%I FOR ALL TO app USING (true) WITH CHECK (true)', t
        );
    END LOOP;
END $$;

-- Append-only ledgers: read and append, never mutate. The revoked UPDATE/DELETE grants
-- (init migration) and the raising trigger remain; this is the third layer, not a
-- replacement for either.
CREATE POLICY app_read ON audit_log FOR SELECT TO app USING (true);
CREATE POLICY app_append ON audit_log FOR INSERT TO app WITH CHECK (true);
CREATE POLICY app_read ON points_transaction FOR SELECT TO app USING (true);
CREATE POLICY app_append ON points_transaction FOR INSERT TO app WITH CHECK (true);

-- application_history is a tombstone (F-APP-08, F-PRV-11): it exists precisely to survive
-- the purge and to warn an exec about a prior rejection. A row a request handler can
-- delete is not a tombstone, so it gets the same three layers as the ledgers.
DROP POLICY app_rw ON application_history;
CREATE POLICY app_read ON application_history FOR SELECT TO app USING (true);
CREATE POLICY app_append ON application_history FOR INSERT TO app WITH CHECK (true);
REVOKE UPDATE, DELETE ON application_history FROM app;

CREATE TRIGGER application_history_no_mutate
    BEFORE UPDATE OR DELETE ON application_history
    FOR EACH ROW EXECUTE FUNCTION raise_on_mutation();

--------------------------------------------------------------------------------------
-- A leaked publishable key must be worthless. Supabase's ALTER DEFAULT PRIVILEGES hands
-- anon/authenticated/service_role REFERENCES, TRIGGER and TRUNCATE on every table created
-- by `postgres`. TRUNCATE is the dangerous one: it is not subject to RLS and does not fire
-- a BEFORE DELETE trigger, so it defeats BOTH layers protecting the append-only tables.
-- Revoke what exists, then stop the defaults from re-granting it on future tables.
--------------------------------------------------------------------------------------

DO $$
DECLARE
    t text;
BEGIN
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public'
    LOOP
        EXECUTE format(
            'REVOKE ALL ON public.%I FROM anon, authenticated, service_role', t
        );
    END LOOP;
END $$;

REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated, service_role;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON TABLES FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL ON TABLES FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM anon, authenticated, service_role;

--------------------------------------------------------------------------------------
-- F-AUTH-02: authentication precedes the application form.
--
-- Signing in creates the auth.users row and a linked public.users profile at role
-- `prospect`. This is a trigger and not FastAPI code because a magic-link sign-in can
-- complete without the API ever being called, and the profile must exist before the
-- first GET /me. The form is then prefilled from the provider (F-AUTH-12 for the avatar).
--------------------------------------------------------------------------------------

CREATE FUNCTION public.handle_new_user() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    -- No email, no profile: this stack has no phone or anonymous sign-in path.
    IF NEW.email IS NULL THEN
        RETURN NEW;
    END IF;

    INSERT INTO public.users (id, email, name_en, photo_ref, roles)
    VALUES (
        NEW.id,
        NEW.email,
        COALESCE(
            NULLIF(NEW.raw_user_meta_data ->> 'full_name', ''),
            NULLIF(NEW.raw_user_meta_data ->> 'name', ''),
            split_part(NEW.email, '@', 1)
        ),
        NULLIF(NEW.raw_user_meta_data ->> 'avatar_url', ''),
        '{prospect}'
    )
    ON CONFLICT DO NOTHING;  -- re-run safe; identity linking never creates a second row

    RETURN NEW;
END $$;

CREATE TRIGGER on_auth_user_created
    AFTER INSERT ON auth.users
    FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- Keep the profile's address in step with the credential's. public.users.email carries the
-- unique index and is what a RoleInvite claim is matched against (F-AUTH-05), so a stale
-- copy means an invite to someone's current address can never be claimed.
CREATE FUNCTION public.handle_user_email_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NEW.email IS NOT NULL AND NEW.email IS DISTINCT FROM OLD.email THEN
        UPDATE public.users SET email = NEW.email WHERE id = NEW.id;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER on_auth_user_email_changed
    AFTER UPDATE OF email ON auth.users
    FOR EACH ROW EXECUTE FUNCTION public.handle_user_email_change();

--------------------------------------------------------------------------------------
-- Role invites: the claim path looks the token hash up on every attempt, and a duplicate
-- would make the "classify the failure" query raise instead of answering.
--------------------------------------------------------------------------------------

CREATE UNIQUE INDEX role_invite_token_hash_key ON role_invite (token_hash);

COMMIT;
