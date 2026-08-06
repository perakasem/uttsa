# UTTSA Membership Portal — Product Requirements

| | |
|---|---|
| **Product** | UTTSA Membership Portal |
| **Operating org** | UTTSA (University of Toronto Thai Students' Association) |
| **Version** | v1.1 |
| **Status** | All decisions resolved. Implementable end to end. |
| **Owner** | Pera, MP |
| **Stack** | React PWA · FastAPI · Supabase Postgres · Supabase Auth (magic link) · Supabase Storage |
| **Timezone** | `America/Toronto` (stored UTC, rendered local) |
| **Currencies** | **CAD and THB. No conversion, ever.** See §6. |

> **How to read this document.** Every requirement has a stable ID (`F-PAY-03`, `NFR-SEC-02`).
> Plans, commits, tests, and review prompts reference these IDs. Do not renumber; append only.
>
> `[D#]` marks an unresolved decision. Do not implement past a `[D#]` — surface it and stop.
> **There are currently none.** References to `D6`, `D8` etc. in the body are provenance,
> pointing back to the resolved-decision table in §2; they are not gates.
>
> If execution diverges from the approved plan, return to plan mode rather than improvising.

---

## 1. Overview

A mobile-first PWA that lets Thai students in the Toronto area apply for membership, register
for events (for themselves and for member guests), and earn or redeem loyalty points for
attending. Executives approve members, create events, check people in at the door, and
broadcast announcements. A **Finance Officer** verifies every payment against the bank.

**The core loop:**

```
apply → approved → register (self + guests) → pick currency → apply points OR a code
      → pay off-platform → upload proof → finance officer verifies (≤48h)
      → tickets emailed to each holder → check in → each holder earns points → redeem next time
```

**Three constraints shape the architecture:**

1. **Payment is off-platform and human-verified.** No card processor. A finance officer
   confirms each payment against the actual bank account. Ticket issuance is therefore
   *asynchronous* — up to 48h after registration. Design for the gap, not around it.

2. **Two currencies, never summed.** The club banks in CAD and THB. There is no exchange rate
   anywhere in this system. Two aggregates per event; two finance summaries; external bookkeeping.

3. **Identity is honor-system at the door.** Auth proves possession of an email address;
   eligibility is self-declared. **The exec approval queue is the only gate** — and the Phase 2
   benefits directory (a partner honouring the card) rests entirely on it. Nobody checks ID at
   an event.

Comparable product: Luma, plus a membership layer, a points economy, and a human
payment-verification step.

---

## 2. Decisions

**Resolved.**

| # | Decision | Resolution |
|---|---|---|
| D1 | Membership fee? | **No fee.** Approval activates immediately. `Order.kind` ∈ {`event`, `merch`}. |
| D2 | What identifies an e-transfer? | **Moot.** A human verifies against the bank. The reference code is a join key, not a fraud control. |
| D3 | Do pending registrations hold a seat? | **Yes**, two-tier (`F-EVT-04`). |
| D4 | Credential mechanism | **Supabase Auth: magic-link OTP *or* Google OAuth**, for every role. No passwords. **Authentication precedes the application form** (`F-AUTH-02`). Exec/Finance/Admin provision via a `RoleInvite` claim link (`F-AUTH-05`). |
| D5 | Points economics | Runtime config, per currency (`F-PTS-08`). |
| D6 | Discount stacking | **Points and codes do not stack.** Exactly one discount per order (`F-PAY-01`). Enforced by a DB `CHECK`. |
| D7 | Guest tickets | **Yes.** See `F-GST`. Each ticket has its own holder, who earns their own attendance points. The buyer earns points for exactly one ticket. |
| D8 | Currency selection | **Member picks at checkout** from the event's accepted set. Immutable for the life of the order. |
| — | OCR | Deferred to Phase 3. Never auto-confirms (`F-PAY-12`). |
| — | Membership photo | Optional. Consequence recorded in `F-CHK-02`. |
| — | Offline double-admit | Accepted risk. Detected, logged, not prevented (`F-CHK-04`). |

| D10 | Non-member guest email | **Issue the ticket anyway.** It is emailed to them, admits them at the door, and links to no account: **no points, attendance recorded against the ticket rather than a user.** See `F-GST`. |
| D9 | Human approval gate? | **Yes. The exec approval queue stays** (`F-APP-04`). "No verification" means no *identity* check at the door (`F-CHK-02`) and no eligibility proof — not an open door to membership. The queue is the only gate, and the Phase 2 benefits directory depends on it. |
| D11 | Pre-purchased ticket tokens + add-on fee? | **Both cancelled, not deferred.** One feature, not two: a token is a pre-bought base-price ticket, and the add-on fee is its top-up for pricier events. The v1.0 spec wrongly described the add-on fee as an independent event surcharge — a transcription error from the source notes. Points cover event incentives; tokens duplicate them at the cost of a second value store, its own currency-scoping problem, and a second refund path. Do not reintroduce either. |

**No decisions remain open.** The spec is implementable end to end.

---

## 3. Goals & Non-Goals

**Goals**

1. Single source of truth for membership, events, tickets, payments, attendance, points.
2. Cut per-event exec workload (verification, check-in, comms) substantially.
3. Drive repeat engagement through a points loop tied to *verified* attendance.
4. Give finance clean, per-currency summaries.

**Non-Goals (v1)**

- Not a payment processor. It *records* payments; a human confirms them.
- **Not an FX or accounting system.** It will never convert, sum across, or compare CAD to THB.
- Not an identity-verification system (decision D4, §2).
- Not a social network. The members directory is a lightweight opt-in list.
- Not a CRM. Comms blasts are broadcasts, not drip campaigns.
- Not internationalized beyond storing Thai-language fields (`NFR-I18N-01`).

---

## 4. Success Metrics

Money metrics are **per currency**. There is no blended revenue figure.

| Metric | Definition | Target |
|---|---|---|
| Approved members | count, status = active | baseline m1, then growth/term |
| Activation rate | % approved attending ≥1 event | ≥ 60% / term |
| Sell-through | tickets issued ÷ capacity | ≥ 80% flagship |
| Show rate | checked-in ÷ tickets issued | ≥ 85% |
| Points engagement | % active members redeeming | ≥ 40% / term |
| **Median verification time** | proof upload → officer decision | **< 24h** (SLA ceiling 48h) |
| **SLA breach rate** | verifications exceeding 48h | < 5% |
| **Pre-event issuance rate** | tickets issued before doors open | **100%** (`F-PAY-09`) |
| Guest conversion | **unlinked** guests who later submit a membership application | tracked, no target yet |
| Repeat attendance | members at ≥2 events | ≥ 35% / term |
| Revenue (CAD) | Σ confirmed `amount_due` where currency = CAD | per event |
| Revenue (THB) | Σ confirmed `amount_due` where currency = THB | per event |

---

## 5. Personas & Roles

1. **Applicant** — submitted, not approved. Sees only their own status.
2. **Member** — approved, active term. Registers for events, buys guest tickets for other
   members, applies points, holds a digital card, opts into the directory.
3. **Exec** — reviews applications, creates events, scans tickets, sends comms, gifts tickets.
   **Cannot verify payment.**
4. **Finance Officer** — verifies payments against the bank accounts, issues refunds, pulls
   the per-currency summaries. May also hold Exec.
5. **Admin / President** — everything, plus role management, audit export, points config,
   PII export, destructive actions.
6. **Guest (P3)** — browses public events, buys without earning points. *Distinct from a
   "guest ticket holder," who is a Member.*

**Provisioning**

- **Members:** **authenticate first, then apply.** The applicant signs in with Google or a
  magic link, which creates the account at role `prospect`; the application form is then
  prefilled from the identity provider (name, email, avatar). Submitting moves them to
  `applicant`. Exec approval moves them to `member`.
- **Exec / Finance / Admin:** an Admin issues a `RoleInvite` to an email; the recipient follows
  a single-use, expiring claim link, authenticates by either method, and lands in the assigned
  role. An existing Member may instead be promoted in place.
- **First Admin:** seeded by a CLI command, never through the UI.
- **Credential for all roles:** Supabase Auth — magic link (OTP) or Google OAuth. No passwords
  stored anywhere. Both providers verify the email; possession *is* the verification.

---

## 6. Money — Read This Before Writing a Migration

Normative. The most likely place for a plausible-looking implementation to be silently wrong.

### 6.1 The rule

**No code path may add, subtract, compare, or convert a CAD amount and a THB amount.**

Enforce in the type system, not by convention:

```python
Money = (minor_units: int, currency: Literal["CAD", "THB"])
```

- Integer minor units. CAD → cents. THB → satang (1/100 baht).
- `Money.__add__`, `__sub__`, and every comparison raise `CurrencyMismatch` on differing
  currencies.
- There is no `to_cad()`, no `exchange_rate` column, no `base_currency` config key. If one
  appears in a diff, the diff is wrong.

**Acceptance:** a test asserts `Money(100,"CAD") + Money(100,"THB")` raises. A second test
greps the repo for `exchange`, `fx_rate`, `convert_currency`, `base_currency` and fails on a hit.

### 6.2 Consequences

**Event pricing is a matrix, not a scalar.** Each `TicketTier` carries a hand-entered price
*per accepted currency*. A currency with no price row for a tier is not accepted for that tier.
No default, no derivation.

| | CAD | THB |
|---|---|---|
| Early bird | $15.00 | ฿350 |
| Member | $20.00 | ฿450 |
| Guest tier | $25.00 | — *(THB not accepted)* |

**CAD-only is the default; THB is a per-event opt-in.** A new event accepts `{CAD}` unless an exec
deliberately enables THB for it (`F-EVT-11` blocks enabling a currency with no `point_value`). This
is a config default, not a scope change: the `Money` type stays dual and the no-conversion rule
(§6.1) is unchanged and unconditional.

**Points redeem at a per-currency rate.** `100 pts = $1.00 CAD` says nothing about THB. Admin
configures `point_value[CAD]` and `point_value[THB]` **independently**. A policy table, not an
FX rate — which is precisely why it does not violate §6.1.

> ⚠️ **Accepted consequence:** the member picks the currency (decision D8, §2), so if the two rates drift
> from real FX, points buy more in one currency than the other. Amounts are trivial. Admin
> re-tunes `point_value[THB]` each term.

**Flat discount codes are currency-bound.** A `flat` code carries an amount per currency, or is
restricted to one currency (`F-DSC-05`). A `percent` code is currency-agnostic.

**Every monetary aggregate is a pair, or it is absent.** There is no "total revenue." Any view
rendering a money figure without a currency label is a bug.

**Finance summaries are one file per accepted currency.** `F-ANL-05` emits an
`event-{id}-<CURRENCY>.csv` for each currency the event accepted (`event-{id}-CAD.csv`, and
`event-{id}-THB.csv` only if THB was accepted), each self-contained with its own total. Not one
file with a currency column. Not a merged sheet.

### 6.3 What is *not* currency-scoped

Points (a unit), attendance, capacity, sell-through, show rate, member counts, ledger balances.
Only the redemption *value* of a point is currency-scoped.

---

## 7. Payment & Verification

### 7.1 What happens

1. Member registers, adds guest holders, picks currency, applies points **or** a code, and sees
   `amount_due` in that currency.
2. The system shows the payment instructions for that currency (Interac e-Transfer for CAD;
   Thai bank / PromptPay for THB) and a **reference code** unique to the order.
3. The member pays in their banking app, pasting the reference code into the memo field.
4. The member uploads a screenshot. The order enters `pending_verification`. The seat is held.
5. A **finance officer** sees the order alongside the screenshot, expected amount, currency, and
   reference code — and confirms it against the actual bank account. **This is the authoritative
   step.**
6. On confirm: points deducted, one ticket issued **per holder**, Wallet passes generated,
   each ticket emailed to its own holder. On reject: reason recorded, buyer notified, seats
   released, waitlist head promoted.

### 7.2 Why this is safe

A faked screenshot fails at step 5, because the officer is looking at the bank, not the image.
The screenshot is a *hint* that speeds the officer's search; the reference code is a *join key*.
Neither is a security control. This is why OCR can be deferred with no loss of integrity — OCR
is a throughput optimization, and throughput is not the constraint at current volume.

**Do not build a fraud-detection layer around the screenshot.** It would be theatre.

### 7.3 The 48h gap is the real risk

Ticket issuance is asynchronous. Three requirements follow:

- **Events sooner than the SLA.** An order for an event within 48h is flagged `urgent`. Within
  12h, checkout warns the member that a ticket may not arrive before doors (`F-PAY-09`).
- **The door must not depend on the ticket.** `F-CHK-05` (manual name search) is a Phase 1
  requirement, not a nicety. `pending_verification` registrations appear in door search flagged
  *"payment pending — admit at exec discretion."*
- **Finance must be nudged, not trusted to poll.** `F-PAY-08` defines the cadence.

---

## 8. Scope & Phasing

| Module | P1 (MVP) | P2 | P3 |
|---|:--:|:--:|:--:|
| **`Money` type + currency guards (`F-MNY`)** | ● | | |
| Auth, magic link, role claims (`F-AUTH`) | ● | | |
| Application + review (`F-APP`) | ● | | |
| Member portal: profile (`F-MEM-01`) | ● | | |
| Digital member card + QR (`F-MEM-02`) | ● | | |
| Membership renewal (`F-MEM-05`) | ● | | |
| Event creation + per-currency price matrix (`F-EVT`) | ● | | |
| Waitlist + seat-release notification (`F-EVT-05`) | ● | | |
| Discount codes (`F-DSC`) | ● | | |
| **Guest tickets (`F-GST`)** | ● | | |
| Registration + points/code checkout (`F-PAY-01..04`) | ● | | |
| **Finance verification queue (`F-PAY-05..09`)** | ● | | |
| Refunds & cancellation (`F-PAY-10`) | ● | | |
| Ticket issuance + per-holder email (`F-TKT-01`) | ● | | |
| Web/PDF fallback ticket (`F-TKT-03`) | ● | | |
| Apple Wallet passes (`F-TKT-02`) | ● | | |
| Google Wallet | | ● | |
| Verifier / check-in (`F-CHK`) | ● | | |
| Manual name-search check-in (`F-CHK-05`) | ● | | |
| Offline scan queue (`F-CHK-04`) | ● | | |
| Points earn/redeem, per-currency value (`F-PTS`) | ● | | |
| Comms blasts, email (`F-COM`) | ● | | |
| Audit logs (`F-AUD`) | ● | | |
| **Per-currency finance summaries (`F-ANL-05`)** | ● | | |
| Analytics | ● basic | ● advanced | |
| Guest pick from members directory | | ● | |
| Event billing / POS | | ● | |
| Benefits directory | | ● | |
| Members directory (opt-in) | | ● | |
| Post-event reflections | | ● | |
| Ticket gifting | | ● | |
| Merch store | | ● | |
| **OCR pre-fill** | | | ● |
| Public event directory | | | ● |
| Public merch store | | | ● |
| Collab / cross-org events | | | ● |

**Phase 1 exit criteria** — all must hold:

1. One real event run end-to-end, ≥15 attendees, **with at least one THB payment and one
   multi-ticket guest order.**
2. 100% of tickets issued before doors open; median verification < 24h.
3. Points ledger sum equals every `member.points_balance` (drift check passes).
4. Zero double-admits with connectivity; one deliberate offline test producing a correctly
   flagged `duplicate_admit`.
5. Finance signs off on both per-currency summaries without hand-editing them.
6. The cross-currency test suite passes, including the repo grep.

---

## 9. Functional Requirements

### F-MNY — Money & Currency (build first)

| ID | Requirement |
|---|---|
| `F-MNY-01` | A `Money` value object: integer minor units + `Currency` enum (`CAD`, `THB`). Immutable. Lives in the domain layer, not a utils module. |
| `F-MNY-02` | Arithmetic and comparison across currencies raise `CurrencyMismatch`. No coercion, no base currency. |
| `F-MNY-03` | Persisted as two columns: `{field}_minor bigint`, `{field}_currency currency_enum`. Never `float`. Never a bare `numeric`. |
| `F-MNY-04` | Serialized to the client as `{ "minor": 2000, "currency": "CAD" }`. The client formats; the client never computes. |
| `F-MNY-05` | Aggregates are `Map<Currency, Money>`. A helper that sums a mixed list raises rather than picking a currency. |

---

### F-AUTH — Authentication, Claims & Roles

| ID | Requirement |
|---|---|
| `F-AUTH-01` | **Supabase Auth: magic-link OTP or Google OAuth**, for every role. No passwords stored. Both providers verify the email; possession is the credential *and* the verification. There is no separate email-verification step. |
| `F-AUTH-02` | **Auth precedes the application.** Signing in creates the `auth.users` row and a linked `users` profile at role `prospect`. The application form is then prefilled from the provider (name, email, avatar). Submitting it moves the role to `applicant`. **The OAuth redirect happens before there is form state to lose.** |
| `F-AUTH-03` | FastAPI verifies the Supabase JWT against the project JWKS on every request. Authorization is checked by role **against the resource**, not the route. Role escalation via request body is impossible (test required). |
| `F-AUTH-04` | Sessions are refreshable and revocable. Role changes take effect on next request. **Scanner sessions are long-lived enough to survive an event with no connectivity** — refresh before doors, not at the door. |
| `F-AUTH-05` | **Role claims.** An Admin issues a `RoleInvite` (email, target role). The recipient receives a single-use, expiring (7d) claim link, authenticates by magic link, and lands in the assigned role. Revocable. An existing Member may instead be promoted in place. |
| `F-AUTH-06` | The first Admin is created by a seed CLI command. |
| `F-AUTH-07` | Application form and OTP requests are rate-limited (per-IP, per-email). |
| `F-AUTH-08` | `finance_officer` is a role independent of `exec`. A user may hold both. **An Exec without the finance role cannot confirm a payment.** |
| `F-AUTH-09` | **No identity or eligibility verification.** University, program, and Thai affiliation are self-declared. The exec approval queue (`F-APP-04`) is the only gate. Nobody checks ID at the door. |
| `F-AUTH-10` | **Identity linking.** A member who applied by magic link may later link Google (and vice versa) from profile settings. Automatic linking on a matching email is permitted **only for providers that return a verified email.** Google does. Any future provider that does not must never auto-link — it is an account-takeover vector. |
| `F-AUTH-11` | **Account lifecycle.** `prospect` (authenticated, no application) → `applicant` (submitted) → `member` (approved). Every authenticated page load routes by state (`F-APP-09`). The review queue filters on `status = 'pending'` (`F-APP-04`). |
| `F-AUTH-13` | **Purge.** A scheduled job hard-deletes: `prospect` accounts with no application after 30 days; `rejected` applications 14 days after the decision. **`pending` applications are never purged** — a slow exec must not cost a member their account. Deleting an account frees the email, so SSO or magic link can start over from scratch. |
| `F-AUTH-14` | **Purge mechanics.** Deletion removes the `auth.users` row (via the Admin API or a `pg_cron` job running as `postgres` — the `app` role cannot). `users`, `membership_application`, and `role_invite` cascade. **`audit_log` and `points_transaction` must not cascade and must carry no FK to `users`** — they store a bare `actor_id` uuid plus a denormalized actor name/email snapshot. A deleted user's audit history survives them. |
| `F-AUTH-12` | The Google avatar, if present, prefills the optional membership photo (`F-APP`). The member may replace or remove it. |

---

### F-APP — Membership Application & Review

| Field | Required | Notes |
|---|:--:|---|
| Full name (English) | ● | |
| Full name (Thai) | | |
| Preferred name | ● | defaults to first name |
| Email | ● | the credential; self-declared |
| University | ● | dropdown: UofT (default), TMU, York, OCAD, Other |
| Program, year | ● | |
| Phone | | |
| How they heard about us | | |
| Photo | | **Optional.** Consequence: `F-CHK-02` degrades to name-only identity check. |
| Code of conduct + privacy consent | ● | checkbox, timestamped, version-stamped |

| ID | Requirement |
|---|---|
| `F-APP-01` | Submit → application `pending`, confirmation email. The account already exists (`F-AUTH-02`); submitting moves `prospect` → `applicant`. |
| `F-APP-02` | **No server-side drafts.** The form is short and mostly prefilled from the identity provider, and the OAuth redirect happens before it (`F-AUTH-02`), so there is no state to lose. A prospect who abandons the form returns to a fresh, re-prefilled `/apply`. Their account persists (`F-AUTH-11`); only untyped-and-unsubmitted text is lost. Recovering that last 5% across a hard refresh is a **client-side `sessionStorage`** concern, never a database status. |
| `F-APP-02a` | Applicant can log in and see `pending` / `approved` / `rejected` (+ optional reason). |
| `F-APP-02b` | A photo uploaded before submit lands in `pending/{user_id}/` and is moved on submit. Orphans are swept with the prospect (`F-AUTH-13`). |
| `F-APP-03` | Duplicate application from the same email rejected. **DB unique constraint**, not app logic. |
| `F-APP-04` | Exec review queue: all fields, sortable by date, filterable by status, batch approve. Filters on `application IS NOT NULL` (`F-AUTH-11`). **This queue is the only membership gate** — the Phase 2 benefits directory depends on it. |
| `F-APP-05` | Approve → create `Member`, assign `membership_id`, start term, welcome email, role → `member`. **Immediate activation; no membership fee.** |
| `F-APP-06` | **Reject** → reason recorded, rejection email carries the reason, role stays `applicant`, portal shows the decision. The account is purged 14 days later (`F-AUTH-13`), after which the person may sign up again from scratch. |
| `F-APP-08` | **Rejection tombstone.** Purging a rejected applicant writes an `ApplicationHistory` row: `email_hash` (salted), decision, reason, `decided_by`, `decided_at`. No PII, no name, no program. When a hashed email reappears in the review queue, the exec sees **"previously rejected on {date}: {reason}"** as a *warning, not a block* — the exec may approve anyway. This is the only thing standing between rejection and an infinite reapplication loop. Disclosed in the privacy notice (`NFR-PRIV-01`). |
| `F-APP-09` | **Routing.** A single `GET /me` returns `{role, application_status}`. Every authenticated load routes on it: no application → `/apply`; `pending` → `/status`; `rejected` → `/status` (with reason); `approved` → `/portal`; `expired` → `/portal` (read-only). **There is no other place this decision is made.** |
| `F-APP-07` | Every decision written to `F-AUD` with actor and timestamp. |

---

### F-MEM — Member Portal

| ID | Requirement |
|---|---|
| `F-MEM-01` | **Profile.** Personal info; membership ID, status, term expiry, points balance, link to the full ledger. |
| `F-MEM-02` | **Digital card.** Name, photo *(if present)*, membership ID, status, expiry, and a QR encoding a **signed, short-lived token** (TTL ≤ 5 min, regenerated on view). Never a raw ID. |
| `F-MEM-03` | Exec/partner scan confirms validity and status. Expired/suspended states distinct without relying on colour (`NFR-A11Y-01`). |
| `F-MEM-04` | **The member card is not a Wallet pass in v1.** A short-lived token cannot live in a static PassKit pass without a pass-update web service. In-app QR only. Wallet card is P2. |
| `F-MEM-05` | **Renewal.** ≤30 days before expiry, a renew action extends the term without re-application and without changing `membership_id`. No payment. On expiry: status → `expired`, portal read-only, cannot register. |
| `F-MEM-06` | **Benefits directory (P2).** Searchable: partner, offer, category, location, redemption method. Exec CRUD with active date ranges. |
| `F-MEM-07` | **Members directory (P2, opt-in).** Opt-in only. Member chooses visible fields. Visible only to logged-in members. Opt-out removes immediately. Once shipped, it becomes the guest picker for `F-GST-02`. |

---

### F-EVT — Event Management (Exec)

**Configuration:** title, description (EN/TH), start/end datetime, venue, cover image,
capacity, waitlist toggle, ticket tiers, **accepted currencies** (default `{CAD}`), points earned
(default from config, overridable), max points redeemable %, **visibility**
(`exec_only` | `members_only` | `public`), `allow_unlinked_guests` (default true),
`max_guests_per_order` (default 3), status (`draft` | `published` | `closed` | `cancelled`).

| ID | Requirement |
|---|---|
| `F-EVT-01` | Draft events invisible to members. Publishing is a distinct, audited action. |
| `F-EVT-02` | Editing price, points, or capacity after publish is allowed and audited. Issued tickets are never retroactively repriced; in-flight orders keep the price quoted at checkout. |
| `F-EVT-03` | **Price matrix.** Each tier defines a price per accepted currency (§6.2). Publishing is **blocked** unless every accepted currency has a price for every tier, or the tier explicitly excludes that currency. No derivation. |
| `F-EVT-04` | **Two-tier seat hold.** `seats_taken = confirmed + held`. `awaiting_payment` (no proof yet) holds seats for **24h**, then expires and releases. `pending_verification` (proof uploaded) holds **indefinitely** until the finance officer decides. Capacity is enforced by a DB constraint or `SELECT … FOR UPDATE` — never a read-then-write. **An order holds `ticket_count` seats, not one.** |
| `F-EVT-05` | **Waitlist.** FIFO. A released seat notifies the head of the queue, who has a **24h claim window** (config). On expiry it passes to the next. Price, points, and discount recomputed at claim time. |
| `F-EVT-06` | Cancelling an event voids all tickets, reverses redeemed points, opens refunds (`F-PAY-10`), invalidates Wallet passes, and notifies every **ticket holder** (not just buyers) and the finance officer, per currency separately. |
| `F-EVT-07` | Tiers exist in the schema always. If an event defines exactly one tier, the selector is hidden. |
| `F-EVT-09` | **Visibility gates who may *register*, not who may *hold* a ticket.** `exec_only` — visible and registrable only to Exec / Finance / Admin (exec socials, planning dinners); it does not appear in the member event list at all. `members_only` — active members. `public` — anyone (P3). An exec registering for an `exec_only` event may still bring guests, subject to `allow_unlinked_guests`. Enforced server-side on the buyer's role at registration; a member fetching an `exec_only` event by ID gets 404, not 403 — its existence is not disclosed. |
| `F-EVT-10` | Visibility, `accepted_currencies`, `allow_unlinked_guests`, and `max_guests_per_order` are editable after publish and audited. Tightening them never invalidates already-issued tickets. |
| `F-EVT-08` | **POS (P2).** Exec registers a walk-up, records method + currency, marks paid, issues a ticket. Same attendance and per-currency revenue reporting. Audited. |
| `F-EVT-11` | **A currency cannot be enabled on an event unless `point_value[<currency>]` is configured** (§6.2, `F-PTS-08`). Otherwise a member could pick that currency, apply points, and hit a null rate. The error names the missing config (e.g. `point_value[THB]`) and links to the points-economy settings. |

---

### F-DSC — Discount Codes

| ID | Requirement |
|---|---|
| `F-DSC-01` | Exec creates codes: type (`percent` \| `flat`), value, usage limit (global), per-member limit, validity window, applicable event IDs (empty = all). |
| `F-DSC-02` | Redemption is atomic: `used_count` increments in the same transaction as the order. Over-limit fails cleanly. |
| `F-DSC-03` | Case-insensitive on input, stored normalized. |
| `F-DSC-04` | Create / edit / deactivate are audited. |
| `F-DSC-05` | **`percent` codes are currency-agnostic. `flat` codes carry an amount per currency**, or are restricted to one currency. A `flat` code applied to an order in a currency it does not define is rejected with a clear error — never converted. |
| `F-DSC-06` | **A code cannot be combined with points** (decision D6, §2). Applying a code clears any applied points and vice versa; the UI presents an either/or. The server rejects an order carrying both. |

---

### F-GST — Guest Tickets

> *As a member, I want to buy tickets for friends — members or not — pay for all of them
> together, and have each member friend earn their own attendance points.*

**Three kinds of ticket holder.**

| Kind | `holder_user_id` | `holder_email` | Earns points | Pass delivered to |
|---|---|---|---|---|
| **Linked** — an active Member | set | set | ✅ to that member | that member |
| **Unlinked** — anyone else, named at checkout | `NULL` | set | ❌ | that person |
| **Bearer** — a ticket the buyer left unassigned | `NULL` | `NULL` | ❌ | **the buyer** |

A bearer ticket is a spare seat. The buyer sees the pass in their own portal and Wallet
alongside their own ticket, and hands it to whoever comes. It admits one person and earns
nobody anything. *A bearer ticket cannot simply be assigned to the buyer's own email — index 9b
(one ticket per person per event) would reject the second one.*

| ID | Requirement |
|---|---|
| `F-GST-01` | An order carries `ticket_count` ≥ 1, capped by `event.max_guests_per_order + 1`. Ticket 1 is held by the **buyer**. For tickets 2..N the buyer **may** supply a holder name and email; **omitting them yields a bearer ticket.** Name is required whenever an email is given, because the door scanner has nothing else to display for an unlinked guest (`F-CHK-02`). |
| `F-GST-02` | **Resolution.** A holder email matching an active Member's (case-insensitive) → **linked**. Any other email → **unlinked**: issued, emailed, valid at the door, earning nothing. No email → **bearer**. Resolution is authoritative at issuance (`payment_confirmed`) and previewed at checkout, so the buyer sees which guests will earn points before paying. In P2 the buyer may pick linked guests from the members directory (`F-MEM-07`). |
| `F-GST-03` | `Ticket.holder_user_id` (nullable) is distinct from `Order.member_id` (the payer). The buyer's points and discount code apply to the **whole order**; guests pay nothing and contribute no points. |
| `F-GST-04` | **A ticket earns attendance points for its holder, if it has one.** Unlinked and bearer tickets earn nobody points. The buyer earns points for exactly one ticket — their own. *This is the anti-farming property: buying ten tickets earns you one person's worth of points, whoever holds them.* |
| `F-GST-05` | **One ticket per person per event**, enforced by two partial unique indexes on `ticket` (constraints 9a, 9b): `(event_id, holder_user_id) WHERE holder_user_id IS NOT NULL` and `(event_id, lower(holder_email)) WHERE holder_email IS NOT NULL`, both further filtered on `status <> 'voided'`. **Both `WHERE` clauses are load-bearing.** Without 9b, unlinked guests could duplicate freely, since Postgres treats NULLs as distinct. Without its `IS NOT NULL` filter, a buyer could hold only one bearer ticket. Checkout gives a friendly error naming the conflict; the indexes catch the race. |
| `F-GST-06` | On confirmation, each ticket is emailed **to its own holder** with its own QR and Wallet pass. **Bearer tickets are delivered to the buyer**, who sees every pass they hold in one place. An unlinked guest's email explains what the ticket is, who bought it, what data is held about them (`F-PRV-05`), and invites them to join UTTSA. The buyer receives a summary listing all tickets and which will earn points. |
| `F-GST-07` | The buyer sees per-ticket check-in status, and holds the bearer passes in their own portal and Wallet. Linked holders see their ticket on their own portal. Unlinked holders have only the email. |
| `F-GST-13` | **Assigning a bearer ticket after purchase is Phase 2.** In P1 a bearer ticket stays a bearer ticket; the holder is whoever presents the QR. |
| `F-GST-08` | Holders cannot be added or changed after `payment_confirmed` in P1. Cancel the order and re-register. |
| `F-GST-09` | **Refunds are whole-order in P1.** Voiding a single ticket is an exec/finance action that releases one seat and issues no refund. Per-ticket refunds are P2. |
| `F-GST-10` | Every seat in a guest order counts against capacity at hold time (`F-EVT-04`), not at confirmation. |
| `F-GST-11` | **Third-party PII.** An unlinked guest never consented to anything. The buyer must affirm they have permission to share the guest's name and email. Unlinked guest records are **excluded from every comms audience except their own transactional ticket email** (`F-COM-01`), and are purged 90 days post-event alongside payment proofs (`NFR-PRIV-02`). |
| `F-GST-14` | The buyer's portal and Wallet show: their own ticket, plus every bearer ticket on their orders. Linked and unlinked guests' passes are **not** shown to the buyer — only their check-in status. |
| `F-GST-12` | **Events control guests.** `Event.allow_unlinked_guests` (default `true`) and `Event.max_guests_per_order` (default 3). An event with `allow_unlinked_guests = false` is genuinely members-only: an unresolvable holder email is rejected at checkout. **Without this toggle, `visibility = members_only` would be a lie.** |

---

### F-PAY — Registration & Payment (core)

#### `F-PAY-01` — Pricing formula (server-authoritative, single currency, single discount)

The currency is fixed before any arithmetic begins. Every term is `Money` in that currency.
The client never computes money.

```
currency = order.currency                             # chosen at step 2, immutable

gross = Σ over tickets of tier.price[currency]        # raises if a tier lacks this currency

# Exactly one discount. Points and codes do not stack. decision D6
discount = 0
  if discount_code:
      discount = code.applied_to(gross, currency)     # F-DSC-05; percent or per-currency flat
  elif points_applied > 0:
      points_cap = event.max_points_redeem_pct × gross
      discount   = min(points_applied × point_value[currency], points_cap)

amount_due = max(0, gross − discount)
```

- `point_value[CAD]` and `point_value[THB]` are **independent** runtime config values (§6.2).
- `max_points_redeem_pct` defaults to `0.50`; per-event override. **Code discounts are not
  capped** — an exec setting a 100% code is doing so deliberately.
- **`amount_due == 0`** (free event, or a 100% code): skip payment and verification entirely.
  Confirm immediately, deduct points, issue tickets. This path must exist and be tested.
- Enforced at the database: `CHECK (discount_code_id IS NULL OR points_applied = 0)`.

#### Flow

| Step | ID | Behaviour |
|---|---|---|
| 1. Select | `F-PAY-02` | Member sees tier prices in every accepted currency, points earnable, remaining capacity. |
| 2. Currency | | Member selects from the event's accepted set (decision D8, §2). Immutable thereafter. If the event accepts exactly one currency, the selector is hidden and the order takes it implicitly. |
| 3. Holders | `F-GST` | Choose tier + quantity. For quantity > 1, enter a holder email per extra ticket. Validated against `F-GST-02` and `F-GST-05` **before** the order is created. |
| 4. Discount | `F-PAY-03` | Apply points **or** a code, not both. Server returns `amount_due` per `F-PAY-01`. Insufficient points / invalid code / currency-incompatible flat code / both-applied → inline error, recompute, no state change. |
| 5. Register | | Order → `awaiting_payment`. `ticket_count` seats held 24h. Payment instructions for the chosen currency + reference code displayed and emailed. |
| 6. Pay | `F-PAY-04` | Member pays off-platform, uploads a screenshot. Order → `pending_verification`. Hold becomes indefinite. Member told: tickets within 48h. |
| 7. Verify | `F-PAY-05` | **Finance officer** confirms against the bank. Confirm → deduct points, issue one ticket per holder, email each holder. Reject → reason, notify buyer, release seats, promote waitlist. |
| 8. Attend | | `F-CHK`. **Attendance points are awarded at check-in, per holder, not at confirmation.** |

#### Supporting requirements

| ID | Requirement |
|---|---|
| `F-PAY-06` | **Verification queue.** Filterable by event, currency, age, `urgent`. Shows the screenshot, expected `amount_due`, currency, reference code, buyer, holders, event. Actions: confirm / reject-with-reason / request-new-proof. Batch confirm. **Sorted by event start time ascending, not submission time** — the event tomorrow outranks the one submitted first. |
| `F-PAY-07` | **Currency is immutable on the order.** To change it, cancel and re-register. There is no re-price path, because a re-price is a conversion. |
| `F-PAY-08` | **Finance notifications.** Digest email to all finance officers on a configurable cadence (default: every 4h, business hours) listing pending verifications. **Immediate separate notification** for any `urgent` order. Daily escalation to Admin for anything older than 36h. |
| `F-PAY-09` | **SLA and urgency.** An order for an event starting within **48h** is flagged `urgent`. Within **12h**, checkout warns the member the ticket may not arrive before doors and to bring ID for name-search check-in. Pre-event issuance rate tracked (§4). |
| `F-PAY-10` | **Refunds & cancellation.** Buyer may self-cancel the whole order until a configurable cutoff (default 48h pre-event); after that, finance-only. Cancellation voids all tickets in the order, reverses redeemed points, invalidates Wallet passes, releases the seats (promoting waitlist heads), and creates a `refund_pending` record **in the currency paid**. Refund sent off-platform, marked `refunded` with a bank reference. Audited. |
| `F-PAY-11` | Payment proof images stored encrypted in a **private** bucket, readable by Finance + Admin only (**not all Execs**), purged **90 days after the event** (`NFR-PRIV-02`). |
| `F-PAY-12` | **OCR (Phase 3).** Pre-fills the officer's queue with an extracted amount and confidence score. It **never auto-confirms.** The officer remains the authority. |

**Acceptance criteria (flow)**

- `amount_due` recomputed server-side immediately before confirmation. A tampered client payload
  cannot change it (test: submit modified `amount_due` → 400, no state change).
- An order with both `discount_code_id` and `points_applied > 0` → 400 at the API and a
  constraint violation at the DB. Both tested.
- Points deducted **only** on finance confirmation. Test: abandon at step 6; balance unchanged.
- Every ticket has a globally unique, tamper-evident, event-scoped QR token.
- Order state machine: `awaiting_payment → pending_verification → payment_confirmed → issued
  → checked_in`, with `cancelled` / `voided` / `expired` / `rejected` reachable from the
  appropriate states. (`draft` is an *event* status, never an order status — do not reuse the
  name.) Illegal transitions raise. **One test per illegal edge.**
- Concurrency: two members racing for the last seat — exactly one wins. Parallel-request test.
- Concurrency: two buyers naming the same guest — exactly one succeeds (`F-GST-05`).
- Currency: an order in THB against a tier with no THB price raises at step 3, not at step 7.

---

### F-TKT — Ticketing & Wallet

| ID | Requirement |
|---|---|
| `F-TKT-01` | On finance confirmation, issue **one ticket per holder** with a signed, event-scoped, single-use QR token, and **email each holder directly**. Email is the primary delivery channel, because issuance is asynchronous and the holder is not on the site when it happens. |
| `F-TKT-02` | Generate an Apple Wallet pass (PassKit) per ticket. One-tap add from the email or portal. |
| `F-TKT-03` | A web/PDF fallback ticket is always available. **Ship this before the Wallet pass** — it takes the Apple Developer account off the critical path. |
| `F-TKT-04` | Passes update or invalidate on event cancellation or ticket void. Requires a PassKit web service; if unbuilt, a pass may show a stale ticket and **the door scanner is the authority**. State this to execs explicitly. |
| `F-TKT-05` | Google Wallet (P2). Until then Android users get `F-TKT-03`. |

---

### F-CHK — Verifier, Check-in & Attendance

| ID | Requirement |
|---|---|
| `F-CHK-01` | Web-based camera scanner (PWA) for execs. |
| `F-CHK-02` | On scan: **valid (admit)** / **already used** (with prior scan time + scanning exec) / **invalid or void** / **wrong event**. Shows the **holder's** name — from their profile if linked, from what the buyer typed if unlinked, and **"Guest of {buyer name}"** if bearer — and photo **if one exists** (never, for unlinked or bearer). The photo is an exec convenience, **not an ID gate** — nobody checks identity at the door. Photo is optional (`F-APP`), often prefilled from Google (`F-AUTH-12`). **Do not build a flow that assumes a photo.** |
| `F-CHK-03` | A valid first scan atomically marks the ticket `checked_in` and writes an `Attendance` row keyed on `ticket_id`. If `holder_user_id` is non-null, it also awards attendance points **to the holder** — never to the buyer. **An unlinked guest checks in normally and earns nothing.** Show rate counts tickets, so it is unaffected. |
| `F-CHK-04` | **Offline queue.** Scans queue locally (IndexedDB) and sync on reconnect. **Conflict:** if two devices admitted the same ticket offline, the earliest local timestamp wins; the later is a flagged `duplicate_admit` incident. Points awarded once, at sync. **Detected, not prevented — accepted risk.** |
| `F-CHK-05` | **Manual name search — Phase 1.** An exec searches by name and checks in manually. Registrations in `pending_verification` appear flagged **"payment pending — admit at exec discretion,"** because the 48h SLA means some paying members arrive ticketless. Manual check-ins are audited and distinguished from scans in analytics. |
| `F-CHK-06` | Voiding a mistaken check-in reverses the holder's earned points (`F-PTS-04`). |

---

### F-PTS — Points

| ID | Requirement |
|---|---|
| `F-PTS-01` | Every change writes an immutable `PointsTransaction` (`earn` \| `redeem` \| `adjust` \| `expire` \| `reversal`) with reason, related event/order/ticket, actor, `balance_after`. |
| `F-PTS-02` | `member.points_balance` is a **denormalized cache** updated in the same DB transaction as the ledger row. A nightly job asserts `SUM(ledger) == balance` per member and alerts on drift. **The ledger is the source of truth.** |
| `F-PTS-03` | Redemption validated server-side against the live balance, inside the transaction. Concurrent redemptions cannot overdraw. |
| `F-PTS-04` | **Balances may go negative only via reversal.** If reversing earned points would overdraw because the member already spent them, the balance goes negative, further redemption is blocked until non-negative, and an exec is notified. Redemptions themselves can never overdraw (`F-PTS-03`). |
| `F-PTS-05` | Admins adjust balances manually with a **mandatory reason**. Audited. |
| `F-PTS-06` | Points expire at membership term end. Expiry writes an `expire` ledger row — never a silent zeroing. Members emailed 14 days prior. |
| `F-PTS-07` | Points are non-transferable and have no cash value. **A buyer cannot redeem points on behalf of a guest, and a guest cannot contribute points to a buyer's order** (`F-GST-03`). Stated in the member terms. |
| `F-PTS-08` | **The entire points economy is runtime config, editable by Admin without a deploy:** earn amounts per action, per-event overrides, `point_value[CAD]`, `point_value[THB]`, per-transaction cap %, expiry policy. Every config change is audited with before/after. |

**Proposed defaults (all editable):**

| Action | Award |
|---|---|
| Verified check-in | 100 pts (per-event override) |
| Post-event reflection (P2) | +25 pts |
| Referral, on approval | +50 pts |

`point_value[CAD] = 0.01` → 100 pts = $1.00. `point_value[THB]` set independently by Admin.
Per-transaction cap: points cover ≤ 50% of `gross`.

---

### F-COM — Comms Blasts

| ID | Requirement |
|---|---|
| `F-COM-01` | Compose subject + rich body. Audience: all members, event registrants, **linked ticket holders**, checked-in attendees, waitlist, or a filtered segment. **Unlinked guests are never a comms audience** (`F-GST-11`) — they receive only their own transactional ticket email. |
| `F-COM-02` | Preview, then send. Record delivery stats. |
| `F-COM-03` | Unsubscribe for non-essential comms. **Transactional emails are exempt.** |
| `F-COM-04` | Sends audited (actor, audience filter, recipient count, timestamp). |

**Transactional email catalogue** — each a template with a test asserting it fires:
application received · magic link / OTP · approved / rejected · registration received (payment
instructions + reference code) · **guest ticket assigned to you** · **payment confirmed +
your ticket** (per holder) · order summary (buyer) · payment rejected · event cancelled ·
refund issued · waitlist seat available · **finance digest** · **urgent verification** ·
**SLA escalation to Admin** · term expiring (14d) · points expiring (14d) · role claim invite.

---

### F-AUD — Audit Logs

| ID | Requirement |
|---|---|
| `F-AUD-01` | Log: application decisions; event create/edit/publish/cancel; price and points-config changes; **payment confirmations and rejections**; refunds; points adjustments; ticket issue/void/gift; check-ins (incl. manual); comms sends; role changes and claim invites; data exports; discount code changes. |
| `F-AUD-02` | Each entry: actor, action, entity type, entity id, before/after, timestamp, source (`portal` \| `pos` \| `system` \| `cli`). |
| `F-AUD-03` | Append-only, enforced **both** by a `BEFORE UPDATE OR DELETE` trigger that raises **and** by revoking `UPDATE`/`DELETE` from the application role. Read-only to Exec/Finance; full read + export to Admin. |

---

### F-ANL — Analytics & Finance Summaries

| ID | Requirement |
|---|---|
| `F-ANL-01` | **Membership:** total, new this term, active vs expired, application funnel. |
| `F-ANL-02` | **Events:** sell-through, show rate (scanned vs manual), points issued/redeemed, revenue **as a per-currency pair**, guest-ticket share split **linked vs unlinked**. |
| `F-ANL-03` | **Points economy:** total outstanding points (a scalar), earn vs burn, top earners/redeemers. Liability *in money* is reported per currency or not at all. |
| `F-ANL-04` | **Operations:** median verification time, SLA breach rate, pre-event issuance rate, `duplicate_admit` incidents, manual check-in share. |
| `F-ANL-05` | **Finance summaries.** Per event, emit one `event-{id}-<CURRENCY>.csv` per accepted currency (e.g. `event-{id}-CAD.csv`, and `event-{id}-THB.csv` only if THB was accepted) — separate, self-contained files, each with its own total. A CAD-only event produces exactly one file, not an empty THB file. **No combined file. No currency column in a merged sheet. No total row spanning currencies.** Rows: buyer, holder, tier, gross, discount, amount due, confirmed at, confirming officer, bank reference. |
| `F-ANL-06` | **Exports:** CSV of members, registrations, attendance, points. Admin-only, audited, privacy-gated. |

---

### Phase 2 & 3 (low fidelity — do not build)

- **Guest picker from the members directory** (`F-MEM-07` → `F-GST-02`).
- **Post-event reflections.** Configurable questions; optional bonus points.
- **Merch store.** Reuses `F-PAY` and the per-currency price matrix. Pickup-only.
- **Ticket gifting.** Exec issues without payment. Flagged `gifted`, attributed, audited.
- **Per-ticket refunds** (`F-GST-09`).
- **OCR (P3).** Pre-fills the finance queue. Never auto-confirms.
- **Public surfaces (P3).** Guest checkout, no points, no membership.
- **Collab events (P3).** Blocked on a governance decision.

---

## 10. Permissions Matrix

| Capability | Applicant | Member | Exec | Finance | Admin |
|---|:--:|:--:|:--:|:--:|:--:|
| Submit application | ● | — | — | — | — |
| View own status | ● | ● | ● | ● | ● |
| Review / approve / reject applications | — | — | ● | — | ● |
| Register for events / redeem points | — | ● | ● | ● | ● |
| Buy guest tickets for other members | — | ● | ● | ● | ● |
| Hold digital member card | — | ● | ● | ● | ● |
| Create / edit / publish / cancel events | — | — | ● | — | ● |
| Set event price matrix | — | — | ● | — | ● |
| Create / edit discount codes | — | — | ● | — | ● |
| **Confirm / reject payment** | — | — | **—** | ● | ● |
| **View payment proof images** | — | — | **—** | ● | ● |
| **Pull per-currency finance summaries** | — | — | — | ● | ● |
| Scan tickets / check in | — | — | ● | ● | ● |
| Manual name-search check-in | — | — | ● | ● | ● |
| Void a single ticket | — | — | ● | ● | ● |
| Send comms blasts | — | — | ● | — | ● |
| View analytics | — | — | ● | ● | ● |
| Issue refunds | — | — | — | ● | ● |
| Manually adjust points | — | — | ≤ 200 pts | — | ● unlimited |
| Configure points economy | — | — | — | — | ● |
| Manage roles / issue claim invites | — | — | — | — | ● |
| View audit logs | — | — | read | read | ● read + export |
| **Export own data (self-serve)** | — | ● | ● | ● | ● |
| **Request own deletion** | ● | ● | ● | ● | ● |
| Action a deletion request | — | — | — | — | ● |
| Export member / PII data | — | — | — | — | ● |

> Deliberate separation of duties: **an Exec creates the event and sets the price; a Finance
> Officer confirms the money.** The same human may hold both roles, but the system records
> which hat they were wearing.

---

## 11. Data Model

Every monetary field is `(_minor bigint, _currency)` per `F-MNY-03`.

- **User** — id *(= `auth.users.id`)*, name_en, name_th, preferred_name, email, phone, university,
  program, year, photo_ref *(nullable)*, roles *(set)*, locale, created_at
- **RoleInvite** — email, target_role, token_hash, issued_by, expires_at, claimed_at, revoked_at
- **MembershipApplication** — user_id, applicant fields, status (`pending` | `approved` |
  `rejected`), reviewer_id, review_note, consent_version, submitted_at, decided_at
- **ApplicationHistory** — email_hash *(salted)*, decision, reason, decided_by, decided_at.
  *Tombstone. Survives account purge. No PII.* (`F-APP-08`)
- **Member** — user_id, membership_id, join_date, term_expiry, status, points_balance *(cache)*,
  directory_opt_in
- **Event** — title/desc (en/th), starts_at, ends_at, venue, capacity, waitlist_enabled,
  accepted_currencies *(set, default `{CAD}`)*, points_earn, max_points_redeem_pct, visibility
  (`exec_only` | `members_only` | `public`), allow_unlinked_guests, max_guests_per_order, status
- **TicketTier** — event_id, name, quantity, sort_order
- **TierPrice** — tier_id, currency, amount_minor · *unique `(tier_id, currency)`*
- **Order** — member_id *(buyer)*, kind (`event` | `merch`), **currency** *(immutable)*,
  ticket_count, gross_minor, discount_code_id, points_applied,
  discount_minor, amount_due_minor, status, reference_code *(unique)*, hold_expires_at,
  urgent *(bool)*, created_at · *unique `(id, currency)` — enables the composite FK below*
- **Ticket** — order_id, event_id, tier_id, **holder_user_id** *(nullable)*, **holder_email**
  *(nullable)*, **holder_name** *(nullable)*, currency, qr_token *(unique)*, wallet_pass_ref,
  gifted_by, status, issued_at. *Linked = both set. Unlinked = email + name only.
  Bearer = neither.*
- **PaymentProof** — order_id, image_ref, uploaded_at
- **PaymentVerification** — order_id, officer_id, decision (`confirmed` | `rejected` |
  `proof_requested`), reason, bank_reference, decided_at
- **Attendance** — ticket_id *(the key — an attendance row always exists)*, holder_user_id
  *(nullable)*, event_id, checked_in_at, method (`scan` | `manual`), scanned_by, device_id,
  sync_status
- **PointsTransaction** — member_id, type, amount, reason, event_id, order_id, ticket_id,
  actor_id, balance_after, created_at *(append-only)*
- **DiscountCode** — code *(normalized, unique)*, type, percent_value, usage_limit,
  per_member_limit, used_count, valid_from, valid_to, applicable_event_ids
- **DiscountCodeAmount** — code_id, currency, amount_minor *(`flat` codes only, `F-DSC-05`)*
- **WaitlistEntry** — event_id, member_id, position, claimed_at, claim_expires_at
- **AuditLog** — actor_id *(bare uuid, no FK, no name)*, action, entity_type, entity_id,
  before, after, source, created_at *(append-only, immutable)*
- **AuditActor** — actor_id, name, email, role_at_time, snapshot_at. *Mutable and deletable.
  The only place an actor's identity lives. Erased on a deletion request; purged at 3 years.*
  (§13.3)
- **Benefit** (P2) · **CommsBlast** · **Reflection** (P2) · **MerchProduct / Variant** (P2)

**Invariants encoded as DB constraints, not application code:**

| # | Constraint | Enforces |
|---|---|---|
| 1 | `membership_application.email` unique | `F-APP-03` |
| 2 | `tier_price` unique `(tier_id, currency)` | `F-EVT-03` |
| 3 | `order.reference_code` unique | `F-PAY-05` |
| 4 | `ticket.qr_token` unique | `F-TKT-01` |
| 5 | `discount_code.used_count <= usage_limit` | `F-DSC-02` |
| 6 | `count(tickets WHERE event_id = X AND status <> 'voided') <= event.capacity` | `F-EVT-04` |
| 7 | `CHECK (discount_code_id IS NULL OR points_applied = 0)` on `order` | `F-DSC-06`, `decision D6` |
| 8 | **`ticket(order_id, currency)` FK → `order(id, currency)`** *and* **`ticket(tier_id, currency)` FK → `tier_price(tier_id, currency)`** | Makes a currency mismatch **unrepresentable**. The single most valuable pair of constraints in the schema. |
| 9a | `UNIQUE (event_id, holder_user_id) WHERE holder_user_id IS NOT NULL AND status <> 'voided'` | `F-GST-05` — one ticket per **member** per event |
| 9b | `UNIQUE (event_id, lower(holder_email)) WHERE holder_email IS NOT NULL AND status <> 'voided'` | `F-GST-05` — one ticket per **person** per event. **Required**: 9a alone is useless for unlinked guests, because Postgres treats NULLs as distinct. The `IS NOT NULL` filters are what permit bearer tickets. |
| 13 | `CHECK (holder_user_id IS NULL OR holder_email IS NOT NULL)` on `ticket` | a linked holder always has an email |
| 10 | No `UPDATE`/`DELETE` on `audit_log`, `points_transaction` — trigger **and** revoked grant | `F-AUD-03`, `F-PTS-01` |
| 11 | **`audit_log` and `points_transaction` carry no FK to `users`, and store no names.** Bare `actor_id` uuid; identity lives in the mutable `audit_actor` side table. An FK would either block a purge or destroy the history; an inline name would make erasure impossible. | `F-AUTH-14`, §13.3 |


---

## 12. Non-Functional Requirements

| ID | Requirement |
|---|---|
| `NFR-CUR-01` | **No cross-currency arithmetic anywhere.** Enforced by `Money` (`F-MNY-02`), constraint 8, and a repo-wide grep test. |
| `NFR-SEC-01` | RBAC on every endpoint, checked against the resource. |
| `NFR-SEC-02` | QR tokens signed, event-scoped, single-use. Card tokens signed, TTL ≤ 5 min. |
| `NFR-SEC-03` | Pricing and points math server-authoritative. No client value trusted. |
| `NFR-SEC-04` | **RLS enabled with a deny-all policy on every table.** FastAPI connects as a dedicated `app` role, never `postgres` or `service_role`. A leaked anon key must be able to do nothing. |
| `NFR-SEC-05` | Payment proof images and PII encrypted at rest. Proofs in a private bucket, served only by short-TTL signed URL to Finance + Admin. |
| `NFR-PRIV-01` | **PIPEDA — see §13**, which is normative and supersedes any summary here. |
| `NFR-PRIV-02` | Payment screenshots purged 90 days post-event. Scheduled, audited. |
| `NFR-PRIV-03` | Members directory strictly opt-in. Member data export and deletion on request. |
| `NFR-PRIV-04` | **Third-party PII.** Unlinked guest names and emails are collected from the buyer, not the subject. Buyer affirms permission (`F-GST-11`); guests are excluded from all marketing audiences and purged 90 days post-event. |
| `NFR-REL-01` | Check-in degrades gracefully offline (`F-CHK-04`). Every mutating endpoint is idempotent on an `Idempotency-Key`. |
| `NFR-A11Y-01` | WCAG AA. Status never conveyed by colour alone. Keyboard nav, SR labels. |
| `NFR-PERF-01` | Mobile-first. Scanner feedback < 300ms. Ticket generation async with a pending state. |
| `NFR-I18N-01` | Thai-language fields stored and displayed where present. **Full UI translation is not a v1 requirement.** Do not wire an i18n library until this is decided. |
| `NFR-AUD-01` | Append-only audit trail. |

---

## 13. Privacy & PIPEDA

Normative. Obligations previously scattered across `NFR-PRIV-*`, `F-APP-08`, `F-GST-11`, and
`F-PAY-11` are consolidated here. PIPEDA applies because UTTSA collects personal information in
the course of a commercial activity — selling tickets and merch. Being a student club does not
exempt you.

### 13.1 Requirements

| ID | Requirement |
|---|---|
| `F-PRV-01` | **Accountability.** A named Privacy Officer (by default the President) is recorded in the privacy notice with a contact address. Not a role in the system — a person in the document. |
| `F-PRV-02` | **Identifying purposes & consent.** The application form states each purpose before collection: membership administration, event ticketing, payment reconciliation, points, and (separately, opt-in) comms. Consent is a checkbox, timestamped, and **version-stamped** — changing the notice does not retroactively re-consent anyone. Marketing consent is separable from membership consent. |
| `F-PRV-03` | **Limiting collection.** Phone, photo, Thai name, and "how you heard about us" are optional and must remain so. **Do not add a required field without a documented purpose.** |
| `F-PRV-04` | **Retention.** Enforced by scheduled jobs, not by intention. See the schedule in §13.2. Every purge is audited. |
| `F-PRV-05` | **Third-party personal information.** An unlinked guest's name and email are supplied by the buyer, not the subject. This is the weakest point in the design and cannot be fully cured. Mitigations, all required: (a) the buyer affirms at checkout that they have the guest's permission; (b) collection is limited to name and email; (c) the guest's ticket email states what is held, why, and how to request deletion; (d) unlinked guests are **excluded from every comms audience** (`F-COM-01`); (e) their records are purged 90 days post-event. **Bearer tickets collect no third-party data at all and are the privacy-preferred default** — surface them in the UI accordingly. |
| `F-PRV-06` | **Individual access.** A member can export **their own** data (profile, applications, orders, tickets, attendance, points ledger) as JSON from their profile, self-serve, without contacting an exec. This is a PIPEDA right, not a feature. |
| `F-PRV-07` | **Deletion & anonymization.** A member may request deletion. Rows referenced by financial or governance records are **anonymized, not dropped**: `users` PII is cleared, `member_id` survives so the points ledger, attendance, and finance summaries stay internally consistent. The request is answered within **30 days** (PIPEDA's statutory limit). Deletion requests form an Admin queue and are audited. |
| `F-PRV-08` | **Data residency.** The Supabase project is provisioned in **`ca-central-1`**, and the transactional email provider processes in Canada or under comparable protection. Cross-border transfer is permitted under PIPEDA but requires notice and equivalent safeguards; picking the Canadian region at project creation costs nothing and removes the question. **This is not changeable later without a migration.** |
| `F-PRV-09` | **Breach response.** A breach creating a real risk of significant harm is reported to the Office of the Privacy Commissioner and to affected individuals as soon as feasible. A breach log is retained **24 months** regardless of whether the breach was reportable. |
| `F-PRV-10` | **Minors.** Some members will be 17. Consent from a minor is valid only if they can reasonably understand the consequences. The privacy notice is written in plain language, at a reading level a first-year can parse without help. No behavioural profiling of any member. |
| `F-PRV-11` | **The rejection tombstone is personal information.** `ApplicationHistory.email_hash` is a salted hash (salt in secrets, per-deployment, never in the repo). It is retained indefinitely, is not reversible without the email, and its purpose — preventing an infinite reapplication loop — is disclosed in the privacy notice (`F-APP-08`). |
| `F-PRV-12` | **Openness.** The privacy notice is published at a stable URL, versioned, and linked from the application form, the ticket email, and the footer. |

### 13.2 Retention schedule

| Data | Retained | Then |
|---|---|---|
| `prospect` account (authenticated, no application) | 30 days | hard delete |
| Rejected application | 14 days after decision | hard delete; tombstone hash retained (`F-PRV-11`) |
| Pending application | **indefinite** | never purged — a slow exec must not cost someone their account |
| Approved member record | membership term + 1 year | anonymize on request, else retain |
| Payment proof images | 90 days post-event | hard delete (`F-PAY-11`) |
| Unlinked guest name + email | 90 days post-event | hard delete (`F-GST-11`) |
| Bearer tickets | n/a | no personal data collected |
| `audit_log` rows | indefinite (append-only) | never deleted — **but see below** |
| `audit_actor` snapshots | 3 years | deleted; `audit_log` keeps an opaque uuid |
| Points ledger, attendance | life of membership | anonymized, not deleted (`F-PRV-07`) |
| Comms delivery stats | 1 year | purge |
| Breach log | 24 months | purge |

### 13.3 The append-only / right-to-erasure conflict

`F-AUD-03` says the audit log can never be `UPDATE`d or `DELETE`d. `F-PRV-07` says a member may
have their personal information erased. Both are correct, and they collide the moment an audit
row stores an actor's name.

**Resolution.** `audit_log` stores a bare `actor_id` uuid and nothing else identifying. The
human-readable snapshot lives in a **separate, mutable, deletable** `audit_actor` table keyed on
that uuid. Erasure deletes the snapshot row. The audit log remains immutable and complete; the
uuid becomes opaque. Nobody has to choose between an intact governance record and a member's
statutory rights.

> This is why constraint 11 forbids an FK from `audit_log` to `users`. The side table is the
> only place a name may live, and it is the only place erasure touches.

---

## 14. Integrations

| Integration | Purpose | Phase | Risk |
|---|---|:--:|---|
| Supabase Auth | Magic-link OTP **and Google OAuth** for all roles | 1 | Low. Configure identity linking to require a verified email (`F-AUTH-10`). |
| Transactional email | Tickets, digests, blasts | 1 | Low — but it is the **primary ticket delivery channel** (`F-TKT-01`). Deliverability matters. Use a real provider, not Supabase's built-in SMTP. |
| Interac e-Transfer (manual) | CAD payment | 1 | Low — human-verified |
| Thai bank / PromptPay (manual) | THB payment | 1 | Low — human-verified |
| Supabase Storage | Payment proofs (private bucket) | 1 | Low |
| Apple Wallet (PassKit) | Ticket passes | 1 | Medium — Apple Developer account ($99/yr) + signing certs. Off the critical path if `F-TKT-03` ships first. |
| Google Wallet | Android parity | 2 | Low |
| OCR engine | Pre-fill finance queue | 3 | Deferred |
| Card processor (Stripe) | Future | — | Documented, not built |

---

## 15. Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| **Cross-currency arithmetic slips in** | Silently wrong money, unnoticed for months | `Money` type (`F-MNY-02`); composite FKs (constraint 8); grep test. **The type system and the schema are the mitigation.** |
| **Ticket not issued before doors** | Paying members turned away | `F-PAY-09` urgency; queue sorted by event start; `F-CHK-05` admits `pending_verification` |
| **Finance officer is a single point of failure** | Pipeline stalls | ≥2 officers; `F-PAY-08` digest + Admin escalation at 36h; batch confirm |
| **Supabase tables shipped without RLS** | Anon key reads the whole database | `NFR-SEC-04` deny-all by default; migration template includes `ENABLE ROW LEVEL SECURITY` |
| **Honor-system membership** | The member card attests only email possession + one exec's approval | **The exec approval queue is the only real gate** (`F-APP-04`). It carries the full weight once partner venues honour the card (P2). Review it as a security control, not a formality. |
| Points arbitrage across currencies | Small revenue leak | Admin re-tunes `point_value[THB]` per term. Accepted. |
| Faked payment screenshots | — | **Largely dissolved.** A human checks the bank. |
| Points-farming via guest tickets | Buyer inflates balance | **Structurally prevented** (`F-GST-04`, `F-GST-05`) |
| Apple Wallet setup cost / Android | Delivery gap | `F-TKT-03` PDF fallback ships first; email is primary |
| Points reversal overdraws | Ledger contradiction | `F-PTS-04` explicit negative-balance rule |
| Offline double-admit | Two people, one ticket | **Accepted.** Detected and flagged (`F-CHK-04`) |
| PII in payment screenshots | Compliance exposure | `NFR-SEC-05`, 90-day purge, Finance-only access |
| **Third-party guest PII collected without the subject's consent** | The weakest point in the design; a PIPEDA complaint waiting to happen | `F-PRV-05`. Cannot be fully cured. **Make bearer tickets the default path in the UI** — they collect nothing. |
| **Supabase project provisioned outside Canada** | Cross-border transfer, unfixable post-launch without a migration | `F-PRV-08`: choose `ca-central-1` at project creation. Zero cost, one dropdown, one chance. |
| Venue connectivity | Door chaos | `F-CHK-04` offline queue + `F-CHK-05` manual fallback |
| Adoption friction | Members revert to Instagram DMs | Mobile-first, emailed tickets, minimal checkout steps |

---

## 16. Architecture

Binding where it names a constraint; suggestive elsewhere.

**Frontend — React PWA**

- Mobile-first. Service worker + IndexedDB for the offline scan queue (`F-CHK-04`).
- **`supabase-js` is used for authentication only.** All data access goes through FastAPI.
  Never call PostgREST directly from the browser; it bypasses every rule in this document.
- No i18n library until `NFR-I18N-01` is decided.

**Backend — FastAPI**

- Verifies the Supabase JWT against the project JWKS. RBAC middleware resolves roles from the
  `users` row, not from JWT claims the client could stale-cache.
- `Money` as a domain value object (`F-MNY-01`). Pydantic serializers, never bare ints in the API.
- Idempotency-key middleware on all mutating routes (`NFR-REL-01`).
- Server-authoritative pricing and points. Recompute before every state transition.

**Database — Supabase Postgres**

- **Provision the project in `ca-central-1`** (`F-PRV-08`). One dropdown at creation, not
  changeable afterwards without a migration.
- **RLS enabled with deny-all on every table** (`NFR-SEC-04`). FastAPI connects as a dedicated
  `app` role with explicit grants, not `postgres` and not `service_role`.
- Money as `bigint` minor units + a `currency` enum. Never `float`, never bare `numeric`,
  never a composite type.
- Append-only tables: `BEFORE UPDATE OR DELETE` trigger raising, **plus** revoked grants
  (constraint 10). Belt and braces, because the trigger survives a grant mistake and vice versa.
- Capacity: `SELECT … FOR UPDATE` on the event row inside the registration transaction.
- **Connection pooling:** FastAPI is a persistent process with its own SQLAlchemy pool, so it
  connects via **Supavisor session mode (port 5432 on the pooler host)** — *not* transaction
  mode (6543). Transaction mode exists for serverless; stacking it under an in-process pool
  buys nothing and costs prepared statements, session-scoped advisory locks, and
  `LISTEN/NOTIFY`. If transaction mode is ever unavoidable: `poolclass=NullPool`,
  `statement_cache_size=0`, `prepared_statement_cache_size=0`, and a unique
  `prepared_statement_name_func`. Assert the port at startup.
- **Advisory locks:** use `pg_advisory_xact_lock()`, never session-scoped `pg_advisory_lock()`.
  Transaction-scoped locks are correct in every pooling mode.
- **One tool owns the schema.** Supabase CLI SQL migrations — not Alembic as well. RLS
  policies, grants, triggers, and partial indexes are SQL regardless.

**Storage — Supabase Storage**

- Private bucket `payment-proofs`. No public URLs. FastAPI mints signed URLs with TTL ≤ 60s
  for Finance + Admin only.

**Scheduled jobs — `pg_cron` (or an external worker)**

Hold expiry (`F-EVT-04`) · waitlist promotion (`F-EVT-05`) · finance digest (`F-PAY-08`) ·
SLA escalation · points expiry (`F-PTS-06`) · balance drift check (`F-PTS-02`) · account purge
(`F-AUTH-13`) · retention purges: payment proofs, unlinked-guest PII, `audit_actor` snapshots,
comms stats (§13.2).

---

## Appendix A — Glossary

- **Member verification** — a member's scannable proof of active membership (card + signed QR).
- **Proof of payment** — the screenshot a member uploads. A *hint* for the finance officer, not
  evidence and not a security control.
- **Reference code** — the identifier the system issues at checkout, unique per order, pasted by
  the member into the transfer memo. A join key for the officer.
- **Finance Officer** — the role authorized to confirm a payment against the bank account.
- **Prospect** — an authenticated user who has not yet submitted an application.
- **Buyer** — the member who pays for an order. Holds ticket 1.
- **Holder** — the member a ticket belongs to. Earns that ticket's attendance points.
- **Linked guest** — a ticket holder who is an active Member. Earns points.
- **Unlinked guest** — a ticket holder named by the buyer who is not a member. Earns nothing.
- **Bearer ticket** — an unassigned ticket. No holder, no personal data, no points; the pass
  sits in the buyer's Wallet. The privacy-preferred way to bring a friend.
- **Hold** — a temporary seat reservation. 24h while `awaiting_payment`; indefinite once
  `pending_verification`.
- **Urgent order** — one for an event starting within 48h. Escalated in the verification queue.
- **Price matrix** — the per-tier, per-currency table of hand-set prices. Never derived.
- **`point_value[currency]`** — an independently configured policy value, not an exchange rate.
- **Points transaction** — an immutable ledger entry.
- **Collab event** — an event co-hosted with another organization (P3).

---

*v1.1. No open decisions. Build plan in `PLAN.md`; start at Chunk 0.*
