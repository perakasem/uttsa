# uttsa

UTTSA Membership Portal and Event Space.

Spec: `docs/prd.md`. Build plan: `docs/plan.md`. Working agreements: `CLAUDE.md`.

## Local setup

```bash
# 1. Database and auth
supabase start
supabase db reset                     # applies every migration

# 2. Environment
cp .env.example .env                  # then fill in from `supabase status`
#    DATABASE_URL, APP_DB_PASSWORD, SUPABASE_URL, SUPABASE_ANON_KEY,
#    SUPABASE_SERVICE_ROLE_KEY, DATABASE_ADMIN_URL
./scripts/bootstrap_local_db.sh       # sets the app_login password (re-run after db reset)

# 3. API
uv sync --all-groups
uv run fastapi dev api/main.py

# 4. First admin
uv run python -m api.cli seed-admin --email you@example.com

# 5. Frontend
cd web && cp .env.example .env
pnpm install --ignore-scripts
pnpm dev                              # http://127.0.0.1:3000
```

`supabase db reset` ends with a `failed to cache migrations catalog … Segmentation fault`
warning on macOS. It is non-fatal — judge success by the `Applying migration` lines.

## Tests

```bash
uv run pytest                         # requires the local stack to be running
uv run pytest -m currency             # cross-currency guard suite
uv run ruff check && uv run mypy api/
cd web && pnpm typecheck && pnpm lint
```

## Known gaps before production

- **Password sign-up is still reachable.** GoTrue has no switch to disable the password
  grant, and `D4`/`F-AUTH-01` say there are no passwords. The mitigation is
  `auth.email.enable_confirmations = true` in the hosted project, so an unconfirmed
  signup cannot obtain a session for an address it does not control. It is `false` locally
  because the test suite mints accounts that way.
- **`F-AUTH-07` rate limiting** is Supabase's stock `[auth.rate_limit]` only. The per-email
  and per-IP limits on the *application form* land with the form itself in chunk 2.
- `skip_nonce_check = true` under `[auth.external.google]` is required for local sign-in.
  It relaxes OIDC replay protection and must not be carried into the hosted config.

## Google sign-in (manual, needs real credentials)

The local stack runs Google OAuth against the real provider, so this is the one flow the
test suite cannot exercise on its own:

```bash
export SUPABASE_AUTH_EXTERNAL_GOOGLE_CLIENT_ID=...
export SUPABASE_AUTH_EXTERNAL_GOOGLE_SECRET=...
supabase stop && supabase start
```

Then sign in with Google, sign out, request a magic link **for the same address**, and
confirm one account with two identities:

```sql
SELECT id, email FROM auth.users WHERE email = 'you@example.com';          -- one row
SELECT provider FROM auth.identities WHERE email = 'you@example.com';      -- google, email
SELECT id, roles FROM public.users WHERE email = 'you@example.com';        -- one row
```
