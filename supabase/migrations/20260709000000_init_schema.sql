-- Chunk 0 init migration: every table in PRD §11, every listed constraint, RLS deny-all
-- everywhere, append-only ledgers, and the `app` role FastAPI connects as.
--
-- The migration is the source of truth for schema. api/db/models.py is a typed mirror;
-- a reflection test fails on drift.

BEGIN;

--------------------------------------------------------------------------------------
-- Enums
--------------------------------------------------------------------------------------

CREATE TYPE currency AS ENUM ('CAD', 'THB');  -- the load-bearing one

CREATE TYPE user_role          AS ENUM ('prospect', 'applicant', 'member', 'exec', 'finance_officer', 'admin');
CREATE TYPE application_status AS ENUM ('pending', 'approved', 'rejected');
CREATE TYPE member_status      AS ENUM ('active', 'expired', 'suspended');
CREATE TYPE event_visibility   AS ENUM ('exec_only', 'members_only', 'public');
CREATE TYPE event_status       AS ENUM ('draft', 'published', 'closed', 'cancelled');
CREATE TYPE order_kind         AS ENUM ('event', 'merch');
CREATE TYPE order_status       AS ENUM (
    'awaiting_payment', 'pending_verification', 'payment_confirmed',
    'issued', 'checked_in', 'cancelled', 'voided', 'expired', 'rejected'
);
CREATE TYPE ticket_status      AS ENUM ('pending', 'issued', 'checked_in', 'voided');
CREATE TYPE discount_type      AS ENUM ('percent', 'flat');
CREATE TYPE payment_decision   AS ENUM ('confirmed', 'rejected', 'proof_requested');
CREATE TYPE attend_method      AS ENUM ('scan', 'manual');
CREATE TYPE sync_status        AS ENUM ('synced', 'queued', 'duplicate_admit');
CREATE TYPE points_txn_type    AS ENUM ('earn', 'redeem', 'adjust', 'expire', 'reversal');
CREATE TYPE role_invite_status AS ENUM ('pending', 'claimed', 'revoked', 'expired');

--------------------------------------------------------------------------------------
-- Tables (FK-safe order)
--------------------------------------------------------------------------------------

-- id matches auth.users.id; no FK to the auth schema at this stage (Supabase manages it).
CREATE TABLE users (
    id             uuid PRIMARY KEY,
    name_en        text NOT NULL,
    name_th        text,
    preferred_name text,
    email          text NOT NULL UNIQUE,
    phone          text,
    university     text,
    program        text,
    year           smallint,
    photo_ref      text,
    roles          user_role[] NOT NULL DEFAULT '{prospect}',
    locale         text NOT NULL DEFAULT 'en',
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE role_invite (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email       text NOT NULL,
    target_role user_role NOT NULL,
    token_hash  text NOT NULL,
    status      role_invite_status NOT NULL DEFAULT 'pending',
    issued_by   uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    expires_at  timestamptz NOT NULL,
    claimed_at  timestamptz,
    revoked_at  timestamptz
);

CREATE TABLE membership_application (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    name_en         text NOT NULL,
    name_th         text,
    preferred_name  text,
    email           text NOT NULL,
    phone           text,
    university      text,
    program         text,
    year            smallint,
    heard_about     text,
    status          application_status NOT NULL DEFAULT 'pending',
    reviewer_id     uuid REFERENCES users (id) ON DELETE SET NULL,
    review_note     text,
    consent_version text NOT NULL,
    submitted_at    timestamptz NOT NULL DEFAULT now(),
    decided_at      timestamptz,
    CONSTRAINT membership_application_email_key UNIQUE (email)  -- constraint 1
);

-- Tombstone. Survives account purge. No PII, no FK (F-APP-08, F-PRV-11).
CREATE TABLE application_history (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email_hash text NOT NULL,
    decision   application_status NOT NULL,
    reason     text,
    decided_by uuid NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE member (
    user_id          uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    membership_id    text NOT NULL UNIQUE,
    join_date        date NOT NULL,
    term_expiry      date NOT NULL,
    status           member_status NOT NULL DEFAULT 'active',
    points_balance   integer NOT NULL DEFAULT 0,  -- denormalized cache; ledger is truth (F-PTS-02)
    directory_opt_in boolean NOT NULL DEFAULT false
);

-- Constraint 6 (capacity: count of non-voided tickets <= capacity) is NOT encoded here.
-- Chunk 3 owns the enforcement path: SELECT … FOR UPDATE on this row inside the
-- registration transaction. Never read-then-write.
CREATE TABLE event (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title_en              text NOT NULL,
    title_th              text,
    description_en        text,
    description_th        text,
    starts_at             timestamptz NOT NULL,
    ends_at               timestamptz NOT NULL,
    venue                 text,
    capacity              integer NOT NULL,
    waitlist_enabled      boolean NOT NULL DEFAULT false,
    accepted_currencies   currency[] NOT NULL,
    points_earn           integer NOT NULL DEFAULT 0,
    max_points_redeem_pct numeric(3, 2) NOT NULL DEFAULT 0.50,  -- a ratio, not money
    allow_unlinked_guests boolean NOT NULL DEFAULT true,
    max_guests_per_order  integer NOT NULL DEFAULT 3,
    visibility            event_visibility NOT NULL DEFAULT 'members_only',
    status                event_status NOT NULL DEFAULT 'draft'
);

CREATE TABLE ticket_tier (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id   uuid NOT NULL REFERENCES event (id) ON DELETE CASCADE,
    name       text NOT NULL,
    quantity   integer,
    sort_order integer NOT NULL DEFAULT 0
);

CREATE TABLE tier_price (
    tier_id      uuid NOT NULL REFERENCES ticket_tier (id) ON DELETE CASCADE,
    currency     currency NOT NULL,
    amount_minor bigint NOT NULL,
    PRIMARY KEY (tier_id, currency)  -- constraint 2, and the target of composite FK 8
);

CREATE TABLE discount_code (
    code_id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code                 text NOT NULL UNIQUE,
    type                 discount_type NOT NULL,
    percent_value        integer,
    usage_limit          integer NOT NULL,
    per_member_limit     integer NOT NULL DEFAULT 1,
    used_count           integer NOT NULL DEFAULT 0,
    valid_from           timestamptz NOT NULL,
    valid_to             timestamptz NOT NULL,
    applicable_event_ids uuid[] NOT NULL DEFAULT '{}',
    CONSTRAINT discount_code_usage_within_limit CHECK (used_count <= usage_limit)  -- constraint 5
);

-- Flat codes only (F-DSC-05): one amount per currency.
CREATE TABLE discount_code_amount (
    code_id      uuid NOT NULL REFERENCES discount_code (code_id) ON DELETE CASCADE,
    currency     currency NOT NULL,
    amount_minor bigint NOT NULL,
    PRIMARY KEY (code_id, currency)
);

-- One currency per order, immutable; every _minor column below is in that currency.
CREATE TABLE "order" (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    member_id        uuid NOT NULL REFERENCES member (user_id),
    kind             order_kind NOT NULL,
    currency         currency NOT NULL,
    ticket_count     integer NOT NULL,
    subtotal_minor   bigint NOT NULL,
    addon_minor      bigint NOT NULL DEFAULT 0,
    gross_minor      bigint NOT NULL,
    discount_code_id uuid REFERENCES discount_code (code_id),
    points_applied   integer NOT NULL DEFAULT 0,
    discount_minor   bigint NOT NULL DEFAULT 0,
    amount_due_minor bigint NOT NULL,
    status           order_status NOT NULL DEFAULT 'awaiting_payment',
    reference_code   text NOT NULL UNIQUE,  -- constraint 3
    hold_expires_at  timestamptz,
    urgent           boolean NOT NULL DEFAULT false,
    created_at       timestamptz NOT NULL DEFAULT now(),
    -- constraint 7: points and codes never stack (D6)
    CONSTRAINT order_one_discount CHECK (discount_code_id IS NULL OR points_applied = 0),
    -- constraint 8 anchor: lets child rows FK on (id, currency)
    CONSTRAINT order_id_currency_key UNIQUE (id, currency)
);

-- Three holder kinds: linked (user_id + email), unlinked (email + name), bearer (neither).
CREATE TABLE ticket (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id        uuid NOT NULL,
    event_id        uuid NOT NULL REFERENCES event (id),
    tier_id         uuid NOT NULL,
    holder_user_id  uuid REFERENCES users (id) ON DELETE SET NULL,
    holder_email    text,
    holder_name     text,
    currency        currency NOT NULL,
    qr_token        text UNIQUE,  -- constraint 4; nullable — issuance is async (up to 48h)
    wallet_pass_ref text,
    gifted_by       uuid REFERENCES users (id) ON DELETE SET NULL,
    status          ticket_status NOT NULL DEFAULT 'pending',
    issued_at       timestamptz,
    -- constraint 13: a linked holder always has an email
    CONSTRAINT ticket_linked_holder_has_email
        CHECK (holder_user_id IS NULL OR holder_email IS NOT NULL),
    -- constraint 8: currency mismatch between ticket, order, and price is unrepresentable
    CONSTRAINT ticket_order_currency_fk
        FOREIGN KEY (order_id, currency) REFERENCES "order" (id, currency),
    CONSTRAINT ticket_tier_currency_fk
        FOREIGN KEY (tier_id, currency) REFERENCES tier_price (tier_id, currency)
);

-- Constraints 9a/9b: one ticket per person per event. BOTH are load-bearing — Postgres
-- treats NULLs as distinct, so without 9b an unlinked guest could hold unlimited tickets.
-- The IS NOT NULL filters are what permit bearer tickets. Do not relax (F-GST-05).
CREATE UNIQUE INDEX ticket_one_per_member_per_event
    ON ticket (event_id, holder_user_id)
    WHERE holder_user_id IS NOT NULL AND status <> 'voided';  -- 9a

CREATE UNIQUE INDEX ticket_one_per_email_per_event
    ON ticket (event_id, lower(holder_email))
    WHERE holder_email IS NOT NULL AND status <> 'voided';    -- 9b

CREATE TABLE payment_proof (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id    uuid NOT NULL REFERENCES "order" (id) ON DELETE CASCADE,
    image_ref   text NOT NULL,
    uploaded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE payment_verification (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id       uuid NOT NULL REFERENCES "order" (id),
    officer_id     uuid REFERENCES users (id) ON DELETE SET NULL,
    decision       payment_decision NOT NULL,
    reason         text,
    bank_reference text,
    decided_at     timestamptz NOT NULL DEFAULT now()
);

-- Keyed on ticket_id — an attendance row always exists. ticket_id is deliberately not
-- unique: offline double-admits are detected (a second row flagged duplicate_admit),
-- never prevented (F-CHK-04).
CREATE TABLE attendance (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id      uuid NOT NULL REFERENCES ticket (id),
    holder_user_id uuid REFERENCES users (id) ON DELETE SET NULL,
    event_id       uuid NOT NULL REFERENCES event (id),
    checked_in_at  timestamptz NOT NULL,
    method         attend_method NOT NULL,
    scanned_by     uuid,
    device_id      text,
    sync_status    sync_status NOT NULL DEFAULT 'synced'
);

CREATE TABLE waitlist_entry (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id         uuid NOT NULL REFERENCES event (id) ON DELETE CASCADE,
    member_id        uuid NOT NULL REFERENCES member (user_id),
    position         integer NOT NULL,
    claimed_at       timestamptz,
    claim_expires_at timestamptz
);

-- Append-only ledger (F-PTS-01). Constraint 11: actor_id and member_id are bare uuids —
-- NO FK to users, no name/email columns. A cascade path from users would either block a
-- purge or destroy the ledger (§13.3). Identity lives in audit_actor.
CREATE TABLE points_transaction (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    member_id     uuid NOT NULL,
    type          points_txn_type NOT NULL,
    amount        integer NOT NULL,
    reason        text NOT NULL,
    event_id      uuid,
    order_id      uuid,
    ticket_id     uuid,
    actor_id      uuid NOT NULL,
    balance_after integer NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- Append-only, immutable (F-AUD-03). Constraint 11 as above: bare actor_id, no names.
CREATE TABLE audit_log (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id    uuid NOT NULL,
    action      text NOT NULL,
    entity_type text NOT NULL,
    entity_id   uuid,
    before      jsonb,
    after       jsonb,
    source      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Mutable, deletable side table — the ONLY place an actor's identity lives (§13.3).
-- Erasure deletes rows here; audit_log keeps an opaque uuid. Deliberately no FK.
CREATE TABLE audit_actor (
    actor_id     uuid PRIMARY KEY,
    name         text NOT NULL,
    email        text NOT NULL,
    role_at_time text NOT NULL,
    snapshot_at  timestamptz NOT NULL DEFAULT now()
);

--------------------------------------------------------------------------------------
-- Constraint 10: append-only triggers (belt) — grants revoked below (suspenders)
--------------------------------------------------------------------------------------

CREATE FUNCTION raise_on_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'append-only table: % not allowed', TG_OP;
END $$;

CREATE TRIGGER audit_log_no_mutate
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION raise_on_mutation();

CREATE TRIGGER points_txn_no_mutate
    BEFORE UPDATE OR DELETE ON points_transaction
    FOR EACH ROW EXECUTE FUNCTION raise_on_mutation();

--------------------------------------------------------------------------------------
-- RLS: deny-all by default on every table (NFR-SEC-04)
--------------------------------------------------------------------------------------

DO $$
DECLARE
    t text;
BEGIN
    FOR t IN
        SELECT tablename FROM pg_tables WHERE schemaname = 'public'
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', t);
    END LOOP;
END $$;

--------------------------------------------------------------------------------------
-- `app` role — what FastAPI connects as. Never postgres, never service_role.
-- Roles are cluster-level and survive `supabase db reset`, hence the guard.
--------------------------------------------------------------------------------------

DO $$
BEGIN
    CREATE ROLE app NOLOGIN;
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

-- Let the local dev/test superuser demote itself via SET ROLE app (honest RLS tests).
GRANT app TO postgres;

GRANT USAGE ON SCHEMA public TO app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app;

-- Constraint 10, second layer: even if a trigger were dropped, app cannot mutate.
REVOKE UPDATE, DELETE ON audit_log, points_transaction FROM app;

COMMIT;
