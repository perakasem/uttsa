# UTTSA Membership Portal

React PWA · FastAPI · Supabase Postgres · Supabase Auth (magic link) · Supabase Storage

Spec: `docs/prd.md`. Current phase plan: `docs/plan.md`. Both are read on demand, not every
session. (Requirement IDs below cite them as `PRD.md` / `PLAN.md`; the files live in `docs/`.)

## Commands

<!-- FILL THESE IN AS SOON AS THE REPO EXISTS. Highest-ROI section of this file. -->

```bash
# backend
uv run fastapi dev api/main.py
uv run pytest                        # all tests
uv run pytest -m currency            # the cross-currency guard suite
uv run ruff check --fix && uv run ruff format
uv run mypy api/

# frontend (cd web/ first; scripts shell out to a bare `pnpm`, so `corepack enable pnpm`
# once, or run ./node_modules/.bin/<tool> directly)
pnpm install --ignore-scripts
pnpm dev
pnpm lint
pnpm typecheck

# database
supabase start                       # local stack
supabase migration new <name>
supabase db reset                    # rebuild local from migrations + seed
./scripts/bootstrap_local_db.sh      # re-set the app_login password after a reset
supabase db push                     # apply to remote

# seed the first admin
uv run python -m api.cli seed-admin --email <addr>

# scheduled jobs that send email, so they are not pg_cron (see Gotchas)
uv run python -m api.cli membership-maintenance   # daily
uv run python -m api.cli event-maintenance        # hourly: hold expiry + waitlist promotion
uv run python -m api.cli finance-notifications    # every 4h, business hours: digest + escalation
```

## Hard rules

**Money.** Never add, subtract, compare, or convert CAD and THB. `Money` is a domain value
object with integer minor units and a currency; cross-currency arithmetic raises
`CurrencyMismatch`. Persist as `{field}_minor bigint` + `{field}_currency`. No `float`, no bare
`numeric`, no composite type. There is no exchange rate, no `to_cad()`, no `base_currency`. If
you are about to write one, stop and surface it.

**Server-authoritative math.** The client never computes money or points. Recompute
`amount_due` server-side before every state transition. Reject any client-supplied amount.
This is why no endpoint accepts a `gross` — the discount-code preview answers "what does
this code do in this currency", never "what will I pay".

**The price matrix is hand-entered, one cell per (tier, currency).** `PUT
/exec/tiers/{id}/prices/{currency}` sets exactly one. There is deliberately no bulk endpoint
and no bulk API method: a call carrying several currencies is a call that invites deriving
one from another. **`ticket_tier.excluded_currencies` is what makes the publish check
decidable** — without it "this tier does not accept THB" and "nobody entered the THB price
yet" are the same state, and `publish_blockers` would have to guess. Both guesses are wrong:
block publish forever, or publish a tier a THB buyer can select and then hit a null price.

**`point_value` is a policy table, not a rate table.** One row per currency, each set
independently by an **Admin** (§10 — not Exec: an exec who could re-tune the redemption value
could discount an event without touching its price). Nothing reads both rows; a redemption
reads the one matching the order's currency. `F-EVT-11` blocks publishing a currency with no
row, and `DELETE /admin/points-config/{currency}` refuses while a published event accepts it
— otherwise an admin could unconfigure THB after publish and recreate exactly the state
F-EVT-11 exists to prevent.

**`payment_instruction` is the same shape as `point_value`** — one hand-entered row per
currency, Admin-only, and nothing reads both. It is deliberately **not** a publish blocker,
though the analogy with `F-EVT-11` suggests one. The analogy does not hold: a missing
`point_value` is unhandled (`pricing.quote` raises rather than read a null rate as zero),
whereas a missing payment instruction degrades gracefully — checkout still prices the order
and still holds the seats. Blocking publish on a gracefully-degrading condition buys nothing.

**Points and discount codes never stack.** Exactly one discount per order. Enforced by a DB
`CHECK` and a 400 at the API. `assert_single_discount` takes `object | None` on purpose:
routes hold a uuid, `pricing.quote` holds a `CodeSpec`, and narrowing it would force one of
them to keep a second copy of the rule.

**`order.points_applied` stores only the points that bought something.** `max_points_redeem_pct`
caps the discount, and the quote then clamps the points to `ceil(discount / minor_per_point)`
— a member offering 5000 against a $2 cap spends what $2 costs, not 5000. Read literally
`F-PAY-01`'s `min()` spends them all; that is a transcription of the formula, not the intent.
`amount_due` is identical either way, so the difference only surfaces in the ledger later.

**`confirm_order` is the single writer for confirmation.** The zero-due path calls it at
checkout and the finance queue calls it later; points are deducted inside it and nowhere
else, which is the only reason "deducted exactly once, in the confirmation transaction" is
checkable. Extend that function — never add a second confirm path.

**The order's event is reached through `ticket.event_id`, and there is no `order.event_id`.**
A ticket row always exists from hold time (`F-GST-10`), so the join is always available. The
column would give one fact two writers that can disagree.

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

**Every new table's migration needs five things, not one:** `ENABLE` + `FORCE ROW LEVEL
SECURITY`, `GRANT ... TO app`, `CREATE POLICY app_rw ... FOR ALL TO app USING (true) WITH
CHECK (true)`, and `REVOKE ALL ... FROM anon, authenticated, service_role`. Supabase's
`ALTER DEFAULT PRIVILEGES` hands those three roles `REFERENCES`, `TRIGGER` and **`TRUNCATE`**
on every table `postgres` creates. `TRUNCATE` bypasses RLS *and* skips `BEFORE DELETE`
triggers, so it defeats **both** layers protecting the append-only tables — a leaked key
that cannot read a row could still empty the audit log. The auth_infra migration revokes
the existing grants and alters the defaults; `test_role_holds_no_grant_of_any_kind` and
`test_future_tables_do_not_inherit_grants` keep it that way. Append-only tables get
`FOR SELECT` + `FOR INSERT` policies only, never `FOR ALL`. `app`'s policies say "the app
may act"; **authorization itself is FastAPI's job** — checked per resource, against roles
read from the `users` row (PRD §16).

**Append-only means three layers: policy, grant, and trigger.** `audit_log`,
`points_transaction`, and `application_history` all carry all three. The tombstone belongs
on that list precisely because it exists to outlive a purged account (`F-APP-08`,
`F-PRV-11`) — a row a request handler can delete is not a tombstone. **It is written at
rejection, by FastAPI, in the same transaction as the decision** — not by the purge job.
The hash is keyed by `APPLICATION_HISTORY_SALT`, which must not reach Postgres, and
`purge_expired_accounts()` is `SECURITY DEFINER` under pg_cron; a tombstone that only
appears once a nightly job has run is missing on precisely the night the job is broken.
`purge_expired_accounts()` deletes, it does not write.

**Idempotency records every completed response, including one with no body.** A 204 is as
dangerous to re-execute as a 200, and `DELETE` returns 204. "Nothing to store" must never be
read as "nothing to protect": only a 5xx or a crash releases a key, because only those leave
the outcome unknown. The client mints one key per *logical operation* and reuses it across
retries — a key generated per HTTP attempt defeats the whole mechanism.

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
  `events.publish_blockers()` and `discounts.applied_to()` return **reasons, not booleans**:
  "cannot publish" sends an exec to Slack, "tier 'Guest' has no THB price" sends them to the
  cell.
  `domain/events.may_see()` is the one implementation of `F-EVT-09` visibility — routes and
  checkout both call it, because a second copy is how one path starts returning 403.
- Seat holds: `api/holds.py`. Checkout: `api/orders.py` (holder resolution, order creation,
  the state machine) over `pricing.quote` and `holds.reserve_seats`. Points ledger:
  `api/points.py` — redemption only; earning, expiry, reversal and the drift check are
  chunk 7. Scheduled work: `api/jobs.py` (+ `api/cli.py` entry points).
- HTTP layer: `api/routes/` — thin. Auth, validation, delegation.
- Migrations: `supabase/migrations/` — the only place schema changes. Alembic is not used.
- Auth: `web/src/auth/` — `supabase-js`, magic link + Google, identity linking in profile.
- Frontend state: React state and context. Persistent client storage is limited to the
  scanner's IndexedDB offline queue and (optionally) the pre-submit application form in
  `sessionStorage`. Nothing else.
- Routing: `GET /me` returns `{id, email, name_en, photo_ref, role, roles,
  application_status, member_status}`. **Every authenticated route guard reads that one
  call**, and only `web/src/routing/RouteGuard.tsx` branches on it (enforced by
  `tests/test_frontend_guards.py`). `member_status` is there because `expired` routes to a
  read-only portal and `application_status` is `approved` in both cases. `role` is the
  single highest-precedence role; `roles` is the raw set, because `finance_officer` is
  independent of `exec`. **A privileged account has no application and never will** — it was
  provisioned by `RoleInvite`, so its `application_status` is null forever. Route on the
  roles *first*; branching on the null alone sends the entire exec team to `/apply`. This is
  the same fact F-AUTH-13 forces the purge to special-case. The guard test greps for the two
  field names, so pages must not name them even in a comment — reword the prose, as with the
  currency grep.
- Styling: one global `web/src/styles.css`, no framework. Rules hang off elements and ARIA
  roles, not a class per node — the markup is semantic, so `<main>`, `<table>`,
  `[role="alert"]` are the selectors. Add a class only when the rule cannot be expressed
  that way, and define it before using it: `test_every_class_name_used_is_defined` fails on
  a `className` with no matching rule, because eslint and tsc both pass on one and the
  symptom is visually-hidden text rendering in plain sight.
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
- `app` is `NOLOGIN` and stays that way. FastAPI authenticates as **`app_login`** (`LOGIN`,
  `NOINHERIT`) and becomes `app` via `connect_args={"server_settings": {"role": "app"}}`,
  which asyncpg sends in the connection startup packet so no individual checkout can skip
  it. `NOINHERIT` is the point: without the switch the connection has *no* privileges, so a
  regression is total and immediate. The password is set by `scripts/bootstrap_local_db.sh`
  from `.env`, **never** in a migration. Do not "fix" a failed connection by connecting as
  `postgres`.
- **`current_setting('is_superuser')` reads `off` after `SET ROLE app` even when the session
  is `postgres`.** The startup assertion therefore checks `session_user` separately — the
  superuser flag alone would wave through exactly the connection it exists to catch.
- **psql does not interpolate `:'var'` in a `-c` string.** Feed SQL over stdin instead
  (`bootstrap_local_db.sh` learned this the hard way).
- The migration's RLS loop and grants cover only tables existing at that point. Every new table's
  migration needs its own `ENABLE`/`FORCE ROW LEVEL SECURITY` **and** `GRANT ... TO app`;
  `test_rls_everywhere` catches a missed RLS, nothing catches a missed grant.
- `edge_runtime` is disabled in `supabase/config.toml` (segfaults locally; not used by this stack).
- **The local stack already issues ES256 JWTs against a published JWKS** — no
  `signing_keys_path`, no generated key file. Verification is asymmetric-only:
  `ALLOWED_ALGORITHMS` excludes every `HS*`, because an `alg: HS256` token signed with the
  *public* key is the standard forgery and refusing symmetric algorithms is the only
  reliable defence. Never pass the token header's own `alg` to `jwt.decode`.
- **Member card tokens are HS256 and are verified by `api/domain/card_token.py`, never by
  `api/auth/jwks.py`.** The two verifiers are separate on purpose: the auth one refuses
  every symmetric algorithm, and feeding a card token to it would either fail or, worse,
  motivate someone to re-enable `HS256` there. Card tokens carry a mandatory
  `typ="member_card"` claim and a distinct secret. `assert_signing_secrets` fails boot when
  `CARD_TOKEN_SECRET` or `APPLICATION_HISTORY_SALT` is unset, `change-me`, or shorter than
  32 bytes — below HMAC-SHA256's block size PyJWT only warns, and a warning is not a control.
- **`str()` on a str-mixin Enum yields `"UserRole.PROSPECT"`, not `"prospect"`.** Always
  serialize with `.value`.
- **SQLAlchemy's `text()` swallows the second colon in `:param::type`.** Cast enums with
  `cast(:param AS user_role)` or the bind silently never binds.
- **A bare `:param IS NULL` in `text()` raises `AmbiguousParameterError`.** asyncpg infers a
  bind's type from how it is used, and a null comparison gives it nothing to infer from.
  Cast *both* sides of an optional filter:
  `cast(:status AS text) IS NULL OR status = cast(:status AS application_status)`. The error
  reads like a driver bug; it is a missing type annotation.
- **An expected-raise inside the `as_app` fixture poisons the transaction.** The statement
  aborts it, so the fixture's `RESET ROLE` fails during teardown and reports *that* instead
  of the assertion the test actually made. Put `as_app.rollback()` in a `finally` after any
  `pytest.raises` block that ran SQL.
- **`from __future__ import annotations` + FastAPI:** a dependency type that is not a
  module-level import fails to resolve, and the parameter silently degrades into a query
  parameter. Symptom is a 422 that looks like a broken test, not a broken route.
- **The purge excludes anyone holding `member`/`exec`/`finance_officer`/`admin`.** F-AUTH-13
  says "prospect with no application after 30 days"; taken literally that deletes every exec
  provisioned by `RoleInvite`, since they have no application and never will.
- pg_cron is available locally and the purge is scheduled through it. The function is
  `SECURITY DEFINER` with `EXECUTE` revoked from `app` — deleting an `auth.users` row is not
  something a request handler may do.
- **A job that sends email is not a pg_cron job.** pg_cron has no email, so anything whose
  transition must be accompanied by a notification lives in `api/jobs.py`, runs as `app`, and
  is scheduled through the CLI (`membership-maintenance`, `event-maintenance`,
  `finance-notifications`). Splitting
  such a job — the SQL half in pg_cron, the email half in Python — gives one fact two writers
  that can disagree, and the failure is silent: a seat released by the database that nobody
  was ever told about. `docs/plan.md` lists hold expiry and waitlist promotion as pg_cron
  work; that wording is wrong and the code is right.
- **`F-PAY-08`'s three notifications differ by memory, not by content.** The digest is
  stateless — it lists whatever is pending on each run, so the cadence is the cron schedule's
  business and `run_finance_notifications` holds no clock. The urgent notice and the 36h
  escalation are once *per order*, and `order.urgent_notified_at` / `order.escalated_at` are
  the whole mechanism; both are stamped **after** the send, so a mail outage costs a retry
  rather than a member nobody was told about. The digest is silent on an empty queue — an
  officer taught that the 4-hourly mail usually says "0 pending" stops opening the one that
  does not. The escalation is addressed to **Admin**, because what it reports is that finance
  has not acted.
- The currency grep scans source only: `dist/` and `build/` are excluded because bundled
  third-party code (supabase-js's realtime socket) contains the forbidden vocabulary. It
  does still read comments — if it flags your prose, reword the prose.
- pnpm 11 reads settings from `pnpm-workspace.yaml`, **not** the `pnpm` field in
  `package.json`, and exits 1 on `ERR_PNPM_IGNORED_BUILDS`. Use
  `pnpm install --ignore-scripts`; the vite build works without esbuild's postinstall.
- **The API and the PWA are different origins, so CORS is load-bearing, not decoration.**
  Allowed origins come from `web_base_url` + `extra_cors_origins`; `Idempotency-Key` must be
  in `allow_headers` or every mutating call fails preflight. `allow_credentials` stays
  **off** — bearer tokens are attached explicitly, and ambient cookies would hand CSRF a
  door for no benefit. pytest speaks ASGI directly and never preflights, so a green suite
  says nothing about whether a browser can reach the API: `tests/test_cors.py` is what does.
- **A test that catches everything into `pytest.skip` can turn a broken stack into a green
  run.** `app_client` deliberately lets startup failures raise. Watch the skip count.
- **The test database is never reset between runs, so anything a test derives from a global
  query gets slower and less deterministic every run.** Two consequences, both bitten:
  * Generate unique test data from `uuid4().hex`, never from `uuid4().int % 100000`. A
    five-digit space collided across a ~500-test suite and produced two unrelated
    intermittent failures that read like logic bugs.
  * **A test asserting the *seeded* state of a global config table is asserting run order.**
    `point_value` and `payment_instruction` are rewritten by other files and committed, so
    "the migration seeds CAD only" is checked against the migration file itself. A test that
    needs the seeded state back must restore it in a fixture, and one that needs "no
    published event accepts THB" must establish that too — see
    `test_points_config.py::cad_only` and `test_payment_instructions.py`.
  * `apply_and_get_id` (`tests/test_application_review.py`) fetches the **entire unfiltered
    application queue** to find one row. **Open, unexplained:** during chunk 3,
    `TestBatchApprove::test_batch_approves_many` failed once with a row reporting `ok=false`,
    then passed in three consecutive full-suite runs and in isolation. Nothing in chunk 3
    writes `membership_application`, `member`, or `membership_id_seq`, and the test's users
    are freshly signed up, so no mechanism was found. If it recurs, start there — and
    `supabase db reset` before concluding anything about a flake.
- `auth.users` enforces one row per address itself, so `handle_new_user`'s `ON CONFLICT`
  fires only when a *profile* already carries the address. In that case the new auth user
  gets no profile row at all and `/me` 401s — acceptable today, but if a flow ever needs
  pre-created profiles, this is the collision to handle first.
- A JWKS fetch that returns an empty key set is treated as a failed fetch, never as "the
  project has no keys" — overwriting a good cache with nothing would 401 all traffic until
  the cooldown expired.
- `supabase db reset` ends with `failed to cache migrations catalog: … exit 139: Segmentation
  fault` on this machine. **Non-fatal and not a migration failure** — it is the pg-delta catalog
  *caching* step running after every migration has already applied (`Applying migration …` lines
  precede it) and after `Restarting containers…`. A second local segfault alongside
  `edge_runtime`. Confirm success by the `Applying migration` lines and a green `pytest`, not by
  the absence of this warning. Do not "fix" it by reordering or splitting migrations.
- Capacity is `SELECT … FOR UPDATE` on the event row inside the registration transaction.
  Never read-then-write. An order holds `ticket_count` seats, not one. **`api/holds.py`
  `reserve_seats()` is the only place seats are taken** — checkout, a waitlist claim, and a
  POS sale all go through it, and `run_event_maintenance` takes the same lock so the job and
  a live checkout cannot both conclude the last seat is theirs.
- **Ticket rows exist at *hold* time, at `status = 'pending'`** (`F-GST-10`). That is what
  makes indexes 9a/9b bite during checkout instead of 48h later. It is **not** issuance:
  `qr_token` stays null and nothing is emailed.
- Ticket issuance is **asynchronous** — up to 48h after registration, gated on a human. Any
  flow that assumes a ticket exists right after payment is wrong. Email is the primary
  delivery channel, not the portal.
- **A `waiting`/`offered`/`claimed` waitlist entry holds a seat that has no ticket yet.**
  `_promote_one_event` counts `offered` *and* `claimed` against capacity: counting only
  `offered` re-offers a seat out from under someone who already accepted it, and two members
  then check out for one place. Over-reserving is recoverable; double-selling is not.
  **Closed in chunk 4:** the claim route re-stamps `claim_expires_at`, so after a claim it
  means *deadline to check out*; `_lapse_unclaimed_offers` sweeps `claimed` alongside
  `offered`; and `orders.create_order` converts a claim, setting `converted` + `order_id`.
  `converted` is terminal and distinct from `claimed` because the ticket rows now hold the
  seat and counting the entry as well would reserve it twice.
- **Open: the waitlist join guard and the promotion job disagree about what a seat is.**
  `POST /events/{id}/waitlist` refuses to enqueue while `count(non-voided tickets) <
  capacity`, counting tickets only, while `_promote_one_event` also counts outstanding
  `offered`/`claimed` entries. So a seat reserved for someone who was offered it reads as
  *available* to the join guard, which tells the next member "1 seat is still available —
  register instead" — and registering takes that seat out from under them. Found during
  chunk 4, out of its plan, not fixed. `tests/test_waitlist_checkout.py` works around it by
  enqueueing everyone before a seat is freed.
- Waitlist `position` is monotonic and **never renumbered**; leaving leaves a gap. FIFO is
  the ordering, not the density. Tell a member `ahead_of_you`, never their raw position.
- Membership photos are **optional**. Any door-scanner UI that assumes a photo exists is wrong.
- `pending_verification` orders hold seats indefinitely; `awaiting_payment` orders hold for 24h.
  **The indefinite hold is a null `hold_expires_at` and nothing else** — `_expire_stale_holds`
  filters on `IS NOT NULL`, so nulling it at `submit_proof` is the whole mechanism. Do not add
  a second "do not expire" flag; two flags can disagree.
- **Chunk 4 owns the `awaiting_payment → pending_verification` transition and takes an opaque
  `image_ref`. Chunk 5 owns the private bucket, the upload, and the signed URLs.** Nothing in
  `api/orders.py` interprets that string.
- **`RETURNING` on an `UPDATE` yields the *new* row.** A status column selected there records
  the value just written, not the one replaced — an audit trail built that way says
  `expired → expired`. Read the old value in a CTE first (`jobs._lapse_unclaimed_offers`).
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
