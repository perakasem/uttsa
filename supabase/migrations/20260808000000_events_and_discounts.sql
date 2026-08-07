-- Chunk 3: events, the price matrix, waitlist, and discount codes
-- (F-EVT-01..11, F-DSC-01..06).
--
-- Chunk 0 created every table this chunk uses. What it could not create was the handful of
-- columns that only become necessary once there is code behind them:
--
--   1. point_value            — F-EVT-11 has nothing to check against without it
--   2. excluded_currencies    — without it, "this tier excludes THB" and "the exec forgot
--                               to enter a THB price" are the same state, and the F-EVT-03
--                               publish check is undecidable
--   3. waitlist lifecycle     — an entry needs a status; `claimed_at IS NULL` cannot tell
--                               "waiting" from "offered, 3 hours left"
--   4. discount code shape    — F-DSC-03 normalization and F-DSC-04 deactivation
--   5. per-member redemption  — F-DSC-01's per-member limit had nowhere to live
--   6. event provenance       — publish/cancel timestamps and the claim window
--
-- Constraint 6 (capacity) is deliberately still NOT a CHECK. Enforcement is
-- `SELECT … FOR UPDATE` on the event row inside the hold transaction (api/holds.py); the
-- index at the bottom of this file is what makes that count cheap.

BEGIN;

--------------------------------------------------------------------------------------
-- point_value (F-EVT-11, F-PTS-08)
--
-- READ THIS BEFORE EDITING. This is a policy table, NOT a conversion rate (PRD §6.2).
-- `point_value[CAD]` and `point_value[THB]` are set independently by an Admin and neither
-- is derived from the other. There is no arithmetic anywhere in this system that reads
-- both rows: a redemption reads exactly one, the one matching the order's currency. If the
-- two drift from real-world FX then points buy slightly more in one currency than the
-- other, and PRD §6.2 accepts that consequence explicitly. Do not add a cross-rate, a
-- base currency, or a derivation — that is the bug this entire schema exists to prevent.
--
-- `minor_per_point` is the minor units one point is worth in that currency:
-- point_value[CAD] = 1 means 100 pts = 100 cents = $1.00. Integer, so redemption stays
-- exact and no float ever touches money.
--
-- No THB row is seeded. Its absence is precisely what F-EVT-11 reports when an exec tries
-- to enable THB on an event.
--------------------------------------------------------------------------------------

CREATE TABLE point_value (
    currency        currency PRIMARY KEY,
    minor_per_point integer NOT NULL CHECK (minor_per_point > 0),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    -- A bare uuid, no FK: same reasoning as audit_log (§13.3). Config outlives the admin
    -- who set it, and a purge must not be blocked by a settings row.
    updated_by      uuid
);

INSERT INTO point_value (currency, minor_per_point) VALUES ('CAD', 1);

-- The five things every new table needs (CLAUDE.md).
ALTER TABLE point_value ENABLE ROW LEVEL SECURITY;
ALTER TABLE point_value FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON point_value TO app;
CREATE POLICY app_rw ON point_value FOR ALL TO app USING (true) WITH CHECK (true);
REVOKE ALL ON point_value FROM anon, authenticated, service_role;

--------------------------------------------------------------------------------------
-- Price matrix (F-EVT-03)
--
-- A tier that does not accept a currency says so out loud. PRD §6.2's worked example is
-- exactly this: a Guest tier priced in CAD with no THB price, which is a valid, publishable
-- event — not an incomplete one. Without this column the publish check has to guess, and a
-- guess in either direction is wrong: block publish forever, or publish a tier a THB buyer
-- can select and then hit a null price.
--------------------------------------------------------------------------------------

ALTER TABLE ticket_tier
    ADD COLUMN excluded_currencies currency[] NOT NULL DEFAULT '{}';

--------------------------------------------------------------------------------------
-- Event provenance and the claim window (F-EVT-01, F-EVT-05, F-EVT-06)
--------------------------------------------------------------------------------------

ALTER TABLE event
    ADD COLUMN created_at           timestamptz NOT NULL DEFAULT now(),
    -- Publishing is a distinct, audited action (F-EVT-01); the stamp is what a reader
    -- checks when the audit log and the status disagree.
    ADD COLUMN published_at         timestamptz,
    ADD COLUMN cancelled_at         timestamptz,
    ADD COLUMN cancellation_reason  text,
    -- F-EVT-05 calls the 24h claim window config. Per event, because a dinner the day
    -- after tomorrow cannot afford to hold a released seat for a full day.
    ADD COLUMN waitlist_claim_hours integer NOT NULL DEFAULT 24
        CHECK (waitlist_claim_hours > 0);

--------------------------------------------------------------------------------------
-- Waitlist lifecycle (F-EVT-05)
--
-- FIFO is `ORDER BY position` among `waiting`. Positions are assigned monotonically under
-- the event row lock and are NEVER renumbered: renumbering on every departure is a write
-- amplification on the one table where ordering is the entire product, and two concurrent
-- departures would race to produce a gap or a duplicate. Gaps are fine — the order is what
-- matters, not the density.
--------------------------------------------------------------------------------------

CREATE TYPE waitlist_status AS ENUM ('waiting', 'offered', 'claimed', 'expired', 'released');

ALTER TABLE waitlist_entry
    ADD COLUMN status      waitlist_status NOT NULL DEFAULT 'waiting',
    ADD COLUMN created_at  timestamptz NOT NULL DEFAULT now(),
    -- Stamped after the notification is sent, not before: a provider outage must mean a
    -- retry, never a claim window that silently burned down while nobody was told.
    ADD COLUMN notified_at timestamptz;

ALTER TABLE waitlist_entry
    ADD CONSTRAINT waitlist_entry_event_position_key UNIQUE (event_id, position);

-- One live slot per member per event. A member who leaves and rejoins gets a new position
-- at the back, which is the honest outcome; the partial filter is what permits that.
CREATE UNIQUE INDEX waitlist_entry_one_live_per_member
    ON waitlist_entry (event_id, member_id)
    WHERE status IN ('waiting', 'offered');

CREATE INDEX waitlist_entry_queue_idx
    ON waitlist_entry (event_id, position)
    WHERE status = 'waiting';

--------------------------------------------------------------------------------------
-- Discount codes (F-DSC-01..06)
--------------------------------------------------------------------------------------

ALTER TABLE discount_code
    -- F-DSC-04: deactivation, not deletion. A code that has been redeemed is part of the
    -- financial record and DELETE would take the redemption rows with it.
    ADD COLUMN active     boolean NOT NULL DEFAULT true,
    ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();

-- F-DSC-03: "case-insensitive on input, stored normalized". The normalization is enforced
-- here rather than in a handler, so the UNIQUE index on `code` genuinely means one code —
-- a handler that forgets to upper() would otherwise mint SPRING25 alongside spring25.
ALTER TABLE discount_code
    ADD CONSTRAINT discount_code_normalized CHECK (code = upper(code));

-- The two types are different shapes, and mixing them is how a flat code ends up with a
-- percent value that silently wins. F-DSC-05: a percent code is currency-agnostic and
-- carries its value here; a flat code carries an amount PER CURRENCY in
-- discount_code_amount and has no scalar value at all.
ALTER TABLE discount_code
    ADD CONSTRAINT discount_code_shape CHECK (
        (type = 'percent' AND percent_value IS NOT NULL AND percent_value BETWEEN 1 AND 100)
        OR
        (type = 'flat' AND percent_value IS NULL)
    );

-- F-DSC-01's per-member limit. Counting `used_count` cannot answer "how many times has
-- THIS member used it", so the limit needs its own rows. Chunk 3 creates the table and
-- reads it; chunk 4 inserts into it inside the order transaction, alongside the
-- used_count increment, so the two can never disagree (F-DSC-02).
CREATE TABLE discount_code_redemption (
    code_id     uuid NOT NULL REFERENCES discount_code (code_id) ON DELETE CASCADE,
    order_id    uuid NOT NULL REFERENCES "order" (id) ON DELETE CASCADE,
    member_id   uuid NOT NULL REFERENCES member (user_id),
    redeemed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (code_id, order_id)
);

CREATE INDEX discount_code_redemption_member_idx
    ON discount_code_redemption (code_id, member_id);

ALTER TABLE discount_code_redemption ENABLE ROW LEVEL SECURITY;
ALTER TABLE discount_code_redemption FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON discount_code_redemption TO app;
CREATE POLICY app_rw ON discount_code_redemption
    FOR ALL TO app USING (true) WITH CHECK (true);
REVOKE ALL ON discount_code_redemption FROM anon, authenticated, service_role;

--------------------------------------------------------------------------------------
-- Capacity read path (F-EVT-04)
--
-- Every hold transaction runs this count while holding the event row lock, so it sits on
-- the critical section of the busiest write path in the system.
--------------------------------------------------------------------------------------

CREATE INDEX ticket_event_active_idx ON ticket (event_id) WHERE status <> 'voided';

-- The hold-expiry job scans for orders whose 24h window has run out. Partial, because
-- `pending_verification` orders carry a null hold_expires_at and hold their seats
-- indefinitely — they must never appear in this scan.
CREATE INDEX order_hold_expires_idx ON "order" (hold_expires_at)
    WHERE hold_expires_at IS NOT NULL;

COMMIT;
