-- Chunk 4: checkout, guests, pricing (F-PAY-01..04, F-GST-01..14, F-PRV-05).
--
-- Chunk 0 created `order`, `ticket` and `payment_proof`; chunk 3 created
-- `discount_code_redemption` and read it without ever inserting. What was missing was
-- everything that only becomes necessary once a member can actually pay:
--
--   1. payment_instruction   — F-PAY-04 shows "the payment instructions for that currency"
--                              and there was nowhere for them to live
--   2. order arithmetic      — `amount_due = gross - discount` was computed in Python and
--                              believed; PRD §11 says an invariant belongs in the schema
--   3. waitlist conversion   — a `claimed` entry held a seat with no order behind it and no
--                              expiry (api/jobs.py names this chunk as the fix)
--
-- What this migration deliberately does NOT add:
--
--   * `order.event_id`. The link to the event runs through `ticket.event_id`, and a ticket
--     row always exists at hold time (F-GST-10). A column here would give one fact two
--     writers that can disagree, which is the failure mode CLAUDE.md warns about for split
--     jobs — and the one that disagrees would be the one finance sorts the queue by.
--   * A capacity CHECK. Still `SELECT … FOR UPDATE` in api/holds.py, unchanged.

-- Outside the transaction block, and IF NOT EXISTS, so a re-run after a partial failure is
-- safe. Postgres permits ALTER TYPE ADD VALUE inside a transaction only if the new value is
-- not used in that same transaction; nothing below writes 'converted', but keeping it out
-- here removes the question entirely.
ALTER TYPE waitlist_status ADD VALUE IF NOT EXISTS 'converted';

BEGIN;

--------------------------------------------------------------------------------------
-- payment_instruction (F-PAY-04, PRD §7.1 step 2)
--
-- One row per currency: Interac e-Transfer details for CAD, Thai bank / PromptPay for THB.
-- Hand-entered by an Admin, exactly like point_value, and for the same reason — these are
-- two independent facts about two banking systems, not one fact expressed twice. Nothing
-- reads both rows: an order renders the one matching its own currency.
--
-- No THB row is seeded. Its absence is a real state — "nobody has set up Thai banking yet"
-- — and it is what publishing a THB event has to report rather than guess at.
--------------------------------------------------------------------------------------

CREATE TABLE payment_instruction (
    currency   currency PRIMARY KEY,
    -- Free text shown to the member and pasted into the registration email. Trimmed-empty
    -- is rejected because a blank instruction reads as "no payment needed".
    body       text NOT NULL CHECK (length(trim(body)) > 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    -- A bare uuid, no FK: same reasoning as point_value and audit_log (§13.3). Config
    -- outlives the admin who set it, and a purge must not be blocked by a settings row.
    updated_by uuid
);

INSERT INTO payment_instruction (currency, body) VALUES (
    'CAD',
    E'Send an Interac e-Transfer to treasurer@uttsa.example.\n'
    'Put your reference code in the message field so the finance officer can find it.'
);

-- The five things every new table needs (CLAUDE.md).
ALTER TABLE payment_instruction ENABLE ROW LEVEL SECURITY;
ALTER TABLE payment_instruction FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON payment_instruction TO app;
CREATE POLICY app_rw ON payment_instruction FOR ALL TO app USING (true) WITH CHECK (true);
REVOKE ALL ON payment_instruction FROM anon, authenticated, service_role;

--------------------------------------------------------------------------------------
-- Order arithmetic (F-PAY-01, NFR-SEC-03)
--
-- "Server-authoritative math" is a property of the code until the database can check it.
-- These constraints are what make a tampered payload unrepresentable rather than merely
-- rejected: even a handler with a bug cannot land a row whose total does not follow from
-- its parts.
--
-- Note what is NOT asserted here: nothing relates points_applied to discount_minor. That
-- would need point_value, which is a per-currency policy row an admin re-tunes, and an
-- order priced under last term's rate must stay valid. The ledger, not a CHECK, is where
-- a redemption is reconciled (F-PTS-02).
--------------------------------------------------------------------------------------

ALTER TABLE "order"
    ADD CONSTRAINT order_ticket_count_positive CHECK (ticket_count >= 1),
    ADD CONSTRAINT order_gross_non_negative    CHECK (gross_minor >= 0),
    -- A discount larger than the gross is a refund nobody authorized; domain/discounts.py
    -- clamps to gross and this is the second half of that guarantee.
    ADD CONSTRAINT order_discount_within_gross CHECK (discount_minor BETWEEN 0 AND gross_minor),
    ADD CONSTRAINT order_amount_due_is_derived CHECK (amount_due_minor = gross_minor - discount_minor),
    ADD CONSTRAINT order_points_non_negative   CHECK (points_applied >= 0);

--------------------------------------------------------------------------------------
-- Waitlist claim -> order (F-EVT-05, closing the chunk 3 handoff)
--
-- `_promote_one_event` counts `offered` AND `claimed` against capacity, so a claim holds a
-- real seat. Chunk 3 left it holding that seat forever: nothing converted a claim into an
-- order and nothing expired it. Two pieces close that.
--
-- `order_id` records which order a claim became, so the seat and the claim are one fact
-- rather than two that have to be correlated by hand.
--
-- `converted` is a terminal status distinct from `claimed`. It has to be distinct: the
-- promotion job excludes it from `outstanding` (the ticket rows now count the seat, and
-- counting both would double-reserve), while a `claimed` entry still needs counting
-- because no ticket exists for it yet.
--------------------------------------------------------------------------------------

ALTER TABLE waitlist_entry
    ADD COLUMN order_id uuid REFERENCES "order" (id);

-- Post-claim, `claim_expires_at` means the deadline to CHECK OUT rather than the deadline
-- to claim — it is re-stamped at claim time. This index serves the maintenance job's sweep
-- for both meanings, since the job now lapses `offered` and `claimed` alike.
CREATE INDEX waitlist_entry_claim_expiry_idx
    ON waitlist_entry (claim_expires_at)
    WHERE status IN ('offered', 'claimed');

COMMIT;
