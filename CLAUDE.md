# UTTSA Membership Portal

React PWA · FastAPI · Supabase Postgres · Supabase Auth (magic link) · Supabase Storage

Spec: `PRD.md`. Current phase plan: `PLAN.md`. Both are read on demand, not every session.

## Commands

<!-- FILL THESE IN AS SOON AS THE REPO EXISTS. Highest-ROI section of this file. -->

```bash
# backend
uv run fastapi dev api/main.py
uv run pytest                        # all tests
uv run pytest -m currency            # the cross-currency guard suite
uv run ruff check --fix && uv run ruff format
uv run mypy api/

# frontend
pnpm dev
pnpm test
pnpm lint

# database
supabase start                       # local stack
supabase migration new <name>
supabase db reset                    # rebuild local from migrations + seed
supabase db push                     # apply to remote

# seed the first admin
uv run python -m api.cli seed-admin --email <addr>
```

## Hard rules

**Money.** Never add, subtract, compare, or convert CAD and THB. `Money` is a domain value
object with integer minor units and a currency; cross-currency arithmetic raises
`CurrencyMismatch`. Persist as `{field}_minor bigint` + `{field}_currency`. No `float`, no bare
`numeric`, no composite type. There is no exchange rate, no `to_cad()`, no `base_currency`. If
you are about to write one, stop and surface it.

**Server-authoritative math.** The client never computes money or points. Recompute
`amount_due` server-side before every state transition. Reject any client-supplied amount.

**Points and discount codes never stack.** Exactly one discount per order. Enforced by a DB
`CHECK` and a 400 at the API.

**Points are earned by the ticket holder, not the buyer.** `ticket.holder_user_id` is nullable:
null means an unlinked guest, who is admitted at the door and earns nothing. One ticket per
person per event, enforced by **two** partial unique indexes — `(event_id, holder_user_id)` and
`(event_id, lower(holder_email))`. The second is not redundant: Postgres treats NULLs as
distinct, so without it an unlinked guest could hold unlimited tickets. This is the anti-farming
property — do not relax it.

**Invariants live in the schema, not in Python.** Before writing a validation function, check
`PRD.md` §11: if it is one of the ten listed constraints, it belongs in a migration.

**RLS on every table, deny-all by default.** FastAPI connects as the `app` role — never
`postgres`, never `service_role`. A leaked anon key must be able to do nothing. New table →
new migration → `ENABLE ROW LEVEL SECURITY` in the same migration, no exceptions.

**`supabase-js` is for auth only.** The browser never talks to PostgREST. All data goes
through FastAPI.

**Auth precedes the application form.** Sign in (Google OAuth or magic link) → `role=prospect`
→ prefilled form → `role=applicant` → exec approves → `role=member`. Never build a flow where
the OAuth redirect fires with unsaved form state on the page. Automatic identity linking is
permitted only for providers returning a verified email.

**Append-only tables** (`audit_log`, `points_transaction`): protected by a raising trigger
*and* revoked grants. Never `UPDATE` or `DELETE` them, and never work around the trigger.
**They carry no FK to `users` and store no names** — a bare `actor_id` uuid. Human-readable
identity lives in the mutable `audit_actor` side table, which is what erasure deletes. Adding
that FK looks like a correctness fix; it is a data-loss bug and a PIPEDA violation. See
`PRD.md` §13.3.

**Never commit secrets.** Service-role keys, JWT secrets, PassKit certs, DB URLs, and the
`ApplicationHistory` email-hash salt. `.env` is gitignored; `.env.example` is not.

**Privacy is `PRD.md` §13 and it is normative.** Retention is enforced by scheduled jobs, not by
intention. Do not add a required field to the application form. Do not add unlinked guests to any
comms audience. Bearer tickets collect no third-party data — prefer them in the UI.

## Process rules

- **If execution diverges from the approved plan, stop and return to plan mode.** Do not
  improvise a fix for an unexpected complication — surface it.
- **`[D#]` in `PRD.md` marks an unresolved decision.** Do not implement past one. Stop and ask.
- Every requirement has a stable ID (`F-PAY-03`). Reference it in the commit message and the
  test name. Never renumber; append only.
- When a plan exposes a wrong assumption about this codebase, add the correction here.

## Architecture pointers

- Domain logic: `api/domain/` — `Money`, pricing, points ledger. Pure, no I/O, heavily tested.
- HTTP layer: `api/routes/` — thin. Auth, validation, delegation.
- Migrations: `supabase/migrations/` — the only place schema changes. Alembic is not used.
- Auth: `web/src/auth/` — `supabase-js`, magic link + Google, identity linking in profile.
- Frontend state: React state and context. Persistent client storage is limited to the
  scanner's IndexedDB offline queue and (optionally) the pre-submit application form in
  `sessionStorage`. Nothing else.
- Routing: `GET /me` returns `{role, application_status}`. **Every authenticated route guard
  reads that one call.** Do not scatter the decision.
- Scanner: `web/src/scanner/` — PWA, service worker, IndexedDB queue, conflict resolution.

## Gotchas

- **Connect via Supavisor session mode (port 5432 on the pooler host), never transaction
  mode (6543).** FastAPI already pools in-process; transaction mode adds nothing and breaks
  prepared statements, session-scoped advisory locks, and `LISTEN/NOTIFY`. Startup asserts the
  port. If transaction mode ever becomes unavoidable: `poolclass=NullPool`,
  `statement_cache_size=0`, `prepared_statement_cache_size=0`, unique
  `prepared_statement_name_func`. All three, not one. Symptom of getting this wrong is an
  intermittent `DuplicatePreparedStatementError` that reads exactly like a race condition.
- **Advisory locks are `pg_advisory_xact_lock()`, never `pg_advisory_lock()`.** Session-scoped
  locks do not survive a pooler.
- The Supabase CLI silently **skips** a migration named `00000000000000_init.sql` — use a real
  timestamp. The init migration is `20260709000000_init_schema.sql`.
- Roles are cluster-level and survive `supabase db reset`: the migration guards `CREATE ROLE app`
  with a `duplicate_object` handler and re-grants idempotently. `GRANT app TO postgres` exists so
  tests can `SET ROLE app` — an honest leaked-key simulation.
- `app` is `NOLOGIN`. Chunk 1 must wire a login path (`ALTER ROLE app LOGIN` + secret, or a login
  role that `SET ROLE app`) — do not "fix" a failed connection by connecting as `postgres`.
- The migration's RLS loop and grants cover only tables existing at that point. Every new table's
  migration needs its own `ENABLE`/`FORCE ROW LEVEL SECURITY` **and** `GRANT ... TO app`;
  `test_rls_everywhere` catches a missed RLS, nothing catches a missed grant.
- `edge_runtime` is disabled in `supabase/config.toml` (segfaults locally; not used by this stack).
- `supabase db reset` ends with `failed to cache migrations catalog: … exit 139: Segmentation
  fault` on this machine. **Non-fatal and not a migration failure** — it is the pg-delta catalog
  *caching* step running after every migration has already applied (`Applying migration …` lines
  precede it) and after `Restarting containers…`. A second local segfault alongside
  `edge_runtime`. Confirm success by the `Applying migration` lines and a green `pytest`, not by
  the absence of this warning. Do not "fix" it by reordering or splitting migrations.
- Capacity is `SELECT … FOR UPDATE` on the event row inside the registration transaction.
  Never read-then-write. An order holds `ticket_count` seats, not one.
- Ticket issuance is **asynchronous** — up to 48h after registration, gated on a human. Any
  flow that assumes a ticket exists right after payment is wrong. Email is the primary
  delivery channel, not the portal.
- Membership photos are **optional**. Any door-scanner UI that assumes a photo exists is wrong.
- `pending_verification` orders hold seats indefinitely; `awaiting_payment` orders hold for 24h.
- **No server-side application drafts.** The form is short, prefilled from the identity
  provider, and the OAuth redirect fires before it. Do not add a `draft` status.
- Purge deletes `prospect` (30d) and `rejected` (14d). **Never `pending`.** Purge runs as
  `postgres`/service-role, not from a request handler.
- Points are deducted on *finance confirmation*, never at checkout.
- Attendance points are awarded at *check-in*, never at confirmation.
- Offline double-admits are **detected, not prevented**. Do not add a prevention mechanism —
  it is an accepted risk and a prevention attempt will break the offline queue.
- Three ticket holder kinds: **linked** (member, earns points), **unlinked** (email + name,
  earns nothing), **bearer** (no holder at all, pass shown to the buyer, earns nothing). A
  buyer's spare tickets are bearers — assigning them the buyer's own email violates index 9b.
- Unlinked guests are third-party PII the subject never consented to. They are **never** a
  comms audience, and they are purged 90 days post-event.
- `Event.visibility` ∈ `exec_only | members_only | public`. It gates who may **register**, not
  who may **hold** a ticket. An `exec_only` event returns 404 to a member, never 403.

## Testing

- Every illegal state-machine transition gets a test that asserts it raises.
- Concurrency tests are required for: last-seat race, duplicate guest assignment, concurrent
  points redemption, discount-code usage limit.
- `pytest -m currency` must include: `Money(100,"CAD") + Money(100,"THB")` raises, and a repo
  grep that fails on `exchange`, `fx_rate`, `convert_currency`, `base_currency`.
- Show evidence, not assertions. Paste the test output.
