# Phase 1 Build Plan — gated chunks

Each chunk is one plan-mode session. **Do not start a chunk until the previous gate passes.**
`/clear` between chunks. Re-enter plan mode for each; do not carry implementation context forward.

Model allocation: **Fable plans and reviews. Sonnet executes.** Reserve Fable for chunks
marked ⚑ — the ones where a wrong architectural call is expensive to unwind.

---

## Chunk 0 ⚑ — Money & schema foundation
**Requirements:** `F-MNY-01..05`, PRD §11 constraints 1–10
**Deliverables**
- `Money` value object + `Currency` enum in `api/domain/money.py`
- Migration: `currency` enum type, all tables, all ten constraints, RLS deny-all everywhere,
  append-only triggers + revoked grants, `app` role with explicit grants
- `pytest -m currency` suite including the repo grep

**Gate**
- [ ] `Money(100,"CAD") + Money(100,"THB")` raises
- [ ] Grep test fails on a planted `exchange_rate` and passes once removed
- [ ] `supabase db reset` succeeds from a clean slate
- [ ] Every table has RLS enabled — verified by a query, not by reading the migration
- [ ] Inserting a `ticket` whose currency differs from its `order` fails at the DB (constraint 8)
- [ ] `UPDATE audit_log` raises

> This chunk exists so that the currency bug is unrepresentable before any feature code is
> written. Do not skip ahead. Everything after this is easier because of it.

---

## Chunk 1 ⚑ — Auth, SSO, roles, claims
**Requirements:** `F-AUTH-01..12`
**Deliverables**
- Supabase magic-link OTP **and Google OAuth**; `supabase-js` in the frontend for auth only
- Auth-first flow: sign in → `role=prospect` → prefilled form → `role=applicant`
- Identity linking, restricted to providers returning a verified email
- FastAPI JWT verification against project JWKS; RBAC middleware resolving roles from the
  `users` row, not from JWT claims
- `RoleInvite` claim flow (issue → single-use expiring link → role assigned)
- `seed-admin` CLI command; purge job (`prospect` 30d, `rejected` 14d, **never** `pending`)
- `audit_actor` side table (mutable) separate from `audit_log` (immutable) — PRD §13.3
- `GET /me` + route guard (`F-APP-09`)
- Idempotency-key middleware
- **Session-mode connection string + a startup assertion on the port**

**Gate**
- [ ] Unauthenticated request to any `/exec/*` or `/admin/*` → 401/403, with a test
- [ ] A `member` calling an exec endpoint → 403, with a test
- [ ] Role escalation via request body is impossible, with a test
- [ ] Google sign-in and magic link land the same email on **one** `auth.users` row
- [ ] A claimed `RoleInvite` cannot be reused
- [ ] A scanner session survives 6h with no refresh
- [ ] App refuses to boot against port 6543 without the transaction-mode connect_args
- [ ] Deleting an `audit_actor` row leaves the `audit_log` row intact with an opaque uuid

---

## Chunk 2 — Applications & member portal
**Requirements:** `F-APP-01..07`, `F-MEM-01..05`
**Blocked on:** `[D9]` — does the approval queue stay?

**Deliverables**
- Single-session application form (no draft status); review queue with batch approve
- Approve/reject → `Member` or rejection + tombstone
- `ApplicationHistory` tombstone surfaced in the queue as a warning
- Profile, digital card with signed 5-min token, renewal
- Transactional emails: application received, approved, rejected, term expiring

**Gate**
- [ ] Sign out mid-form, sign back in: lands on a fresh `/apply`, re-prefilled from the provider
- [ ] Duplicate email rejected by the DB constraint, not by a Python check
- [ ] Purging a rejected user leaves their `audit_log` rows intact and readable
- [ ] A purged email can sign up again, and the exec sees the prior-rejection warning
- [ ] A `pending` application 60 days old is **not** purged
- [ ] Card QR token expires in ≤5 min and cannot be replayed
- [ ] Approve → `Member` row + `membership_id` + welcome email, all in one transaction
- [ ] Expired member cannot register for an event

---

## Chunk 3 ⚑ — Events, price matrix, waitlist
**Requirements:** `F-EVT-01..07`, `F-DSC-01..06`

**Deliverables**
- Event CRUD, draft/publish/cancel, tiers
- Per-currency price matrix; publish blocked on a missing price
- Two-tier seat hold (24h `awaiting_payment`, indefinite `pending_verification`)
- Waitlist FIFO + 24h claim window
- Discount codes incl. per-currency flat amounts and the no-stacking check
- ~~`pg_cron`: hold expiry, waitlist promotion~~ → **`api/jobs.py::run_event_maintenance`,
  run as `app` via `uv run python -m api.cli event-maintenance`.** Corrected during
  execution: waitlist promotion sends email and pg_cron cannot, so splitting the two would
  give one fact two writers that can disagree. Same reasoning as `membership-maintenance`.

**Gate**
- [ ] Publishing an event with a tier missing a THB price fails with a clear error
- [ ] Two parallel requests for the last seat: exactly one wins (concurrency test)
- [ ] An order holds `ticket_count` seats, not one
- [ ] A `flat` CAD-only code applied to a THB order is rejected — **not converted**
- [ ] Hold expiry releases seats and promotes the waitlist head

---

## Chunk 4 ⚑ — Checkout, guests, pricing
**Requirements:** `F-PAY-01..04`, `F-GST-01..12`

**Deliverables**
- Currency selection (immutable), tier + quantity, optional guest name + email
- Linked / unlinked / **bearer** resolution, previewed at checkout, authoritative at issuance
- `allow_unlinked_guests` / `max_guests_per_order` enforcement
- Buyer permission affirmation for third-party PII (`F-PRV-05`)
- `F-PAY-01` pricing function — pure, in the domain layer, exhaustively tested
- Points **or** code, never both
- Order creation, seat hold, reference code, payment instructions per currency
- **Added during execution:** `payment_instruction`, an Admin-only table shaped like
  `point_value` — `F-PAY-04` shows "the payment instructions for that currency" and there
  was nowhere for them to live. It is deliberately *not* a publish blocker (see `CLAUDE.md`).
- **Added during execution:** the waitlist claim → order conversion and the claim's own
  expiry, closing the seat leak chunk 3 recorded in `api/jobs.py`.
- **Split:** chunk 4 owns the `awaiting_payment → pending_verification` transition taking an
  opaque object ref; the private bucket and signed URLs stay in chunk 5.

**Gate**
- [ ] `amount_due` recomputed server-side; a tampered payload → 400, no state change
- [ ] Order with both a code and points → 400 at the API **and** a constraint violation at the DB
- [ ] `amount_due == 0` path skips payment entirely and issues tickets
- [ ] Two buyers naming the same guest: exactly one succeeds (concurrency test)
- [ ] A guest already holding a ticket to that event is rejected, naming the conflict
- [ ] **Two unlinked guests with the same email → the second is rejected by index 9b**
- [ ] An unlinked guest on an `allow_unlinked_guests = false` event is rejected at checkout
- [ ] A buyer holds their own ticket **plus three bearer tickets** — indexes 9a/9b permit it
- [ ] A member fetching an `exec_only` event by ID gets **404**, not 403
- [ ] Points unchanged after abandoning at the payment step

---

## Chunk 5 — Finance verification queue
**Requirements:** `F-PAY-05..12`, `F-AUD-01..03`

**Deliverables**
- Proof upload → private Supabase Storage bucket, signed URLs ≤60s, Finance+Admin only
- Verification queue **sorted by event start time ascending**, filterable, batch confirm
- Confirm → deduct points, issue one ticket per holder, generate passes, email each holder
- Reject → reason, notify, release seats, promote waitlist
- `urgent` flag (<48h), member warning (<12h)
- Finance digest job, 36h Admin escalation
- Audit log wired to every sensitive action

**Gate**
- [ ] An Exec without the finance role gets 403 on confirm and cannot read a proof image
- [ ] Points deducted exactly once, inside the confirmation transaction
- [ ] Rejecting an order releases its seats and promotes the waitlist
- [ ] Queue sorts by event start, not submission time — with a test
- [ ] Audit entries carry actor, before, after, source

---

## Chunk 6 — Tickets & Wallet
**Requirements:** `F-TKT-01..04`
**Order matters:** PDF fallback first, PassKit second.

**Gate**
- [ ] Every holder receives their own email with their own QR
- [ ] PDF ticket works with zero Apple dependencies
- [ ] QR token is event-scoped: scanning it at a different event fails
- [ ] Voiding a ticket invalidates the pass or, if the update service is unbuilt, the scanner
      still rejects it

---

## Chunk 7 ⚑ — Door: scanner, offline queue, check-in
**Requirements:** `F-CHK-01..06`, `F-PTS-01..08`

**Deliverables**
- PWA camera scanner; four scan outcomes; holder name + optional photo
- IndexedDB offline queue, sync, earliest-timestamp-wins conflict resolution,
  `duplicate_admit` incident flag
- Manual name search showing `pending_verification` as "payment pending — admit at exec discretion"
- Attendance rows + points awarded **to the holder**, at check-in, atomically
- Points ledger, drift check job, negative-balance-on-reversal rule

**Gate**
- [ ] Airplane-mode test: 10 scans queued, synced correctly on reconnect
- [ ] Same ticket scanned on two offline devices → one admit, one flagged `duplicate_admit`
- [ ] Points awarded once, at sync, to the holder — not the buyer
- [ ] An unlinked guest checks in, gets an `Attendance` row, and earns no points
- [ ] Voiding a check-in reverses points; if the member spent them, balance goes negative and
      further redemption is blocked
- [ ] `SUM(points_transaction) == member.points_balance` for every member
- [ ] Scanner UI renders correctly for a member with no photo

---

## Chunk 8 — Comms, analytics, finance summaries, privacy
**Requirements:** `F-COM-01..04`, `F-ANL-01..06`, `F-PRV-01..12`

**Deliverables**
- Self-serve data export (`F-PRV-06`); deletion request queue with 30-day SLA (`F-PRV-07`)
- All retention purge jobs from §13.2; breach log
- Published, versioned privacy notice

**Gate**
- [ ] A member exports their own data without contacting an exec
- [ ] Deletion anonymizes `users` PII and leaves the points ledger internally consistent
- [ ] Unlinked guests appear in **no** comms audience
- [ ] Every row in the §13.2 retention schedule has a job, and each job is audited
- [ ] The Supabase project is in `ca-central-1`
- [ ] `event-{id}-CAD.csv` and `event-{id}-THB.csv` are separate, self-contained files
- [ ] **No code path produces a combined total.** Verified by the currency suite.
- [ ] Transactional emails are exempt from unsubscribe
- [ ] Every template in the `F-COM` catalogue has a test asserting it fires

---

## Per-chunk protocol

1. Enter plan mode. Point at `PRD.md` and the requirement IDs for this chunk only.
2. Ask for: files to be edited, functions modified in each, order of operations, test impact.
3. Review the plan. Reject wrong assumptions **before** any code exists.
4. Fresh Fable context: attack the plan. "What breaks? What did this miss?"
5. Sonnet executes. *"Do step one, then stop and show me."*
6. Fresh subagent reviews the diff against `PLAN.md` and the requirement IDs. It sees only the
   diff and the criteria — not the reasoning that produced the change.
7. Gate checklist passes, with evidence pasted, not asserted.
8. Fold any wrong assumption the plan exposed into `CLAUDE.md`.
9. `/clear`.

**Pre-sprint:** none blocking. The OCR fixture corpus is no longer needed for Phase 1 — it
moves to Phase 3 alongside `F-PAY-12`.

**All decisions resolved.** Every chunk is unblocked. Start at Chunk 0.
