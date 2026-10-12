# Architecture

One React PWA on Supabase. The browser talks to Supabase directly. Anything that must be trusted runs in a Postgres function.

```
Applicant (anon) ──rpc: request_membership──► Postgres (membership_requests)

Member phone ──(Google session)──► Supabase Auth
     │  reads own rows (RLS), subscribes to own redemptions (Realtime)
     │  rpc: self_report, undo_self_report, report_bill
     ▼
  Postgres ◄── rpc: verify_scan, lookup_member ──(link token)── Partner scanner
     ▲
     └── Admin (Google session, in `admins`): table editor, /admin page,
         Edge Function `invite-member` (service role; also approves requests)
```

## Rotating code

The card QR encodes a short string:

```
v1.<member_code>.<sig>
```

- `member_code`: the human-readable member ID, e.g. `M-4F7K2`
- `window`: `floor(unix_seconds / 30)`
- `sig`: the first 16 hex characters of `HMAC-SHA256(secret, member_code + ":" + window)`
- `secret`: 32 random bytes per member

$$\text{sig} = \operatorname{trunc}_{16}\Big(\operatorname{HMAC}_{\text{SHA-256}}\big(k_m,\ \text{member\_code} \,\Vert\, \texttt{":"} \,\Vert\, \lfloor t/30 \rfloor\big)\Big)$$

The client computes this with Web Crypto. The server recomputes it with `pgcrypto` and accepts windows `w-1`, `w` and `w+1`. Both sides must build the message string identically; share test vectors between `src/lib/code.test.ts` and the database tests.

Cut line: if rotation is not working by gate 3, drop the window from the message (static signed code). The payload format and `verify_scan` signature do not change.

## Tables

| Table | Columns | Notes |
| --- | --- | --- |
| `members` | `id`, `auth_user_id` (nullable, unique), `member_code` (unique), `full_name`, `preferred_name` (nullable), `email` (unique), `status` (`invited`, `active`, `inactive`), `level` (`member_level`, nullable), `institution` (`institution`, nullable), `institution_other` (nullable), `major` (nullable), `marketing_consent_at` (nullable), `expires_at` (nullable), `created_at` | Leave room for portal fields. Do not put secrets here. The detail columns are nullable for members added before them; `complete_setup` requires them from now on. `marketing_consent_at` is the consent record (CASL): null means no consent |
| `membership_requests` | `id`, `email`, `full_name`, `level`, `institution`, `institution_other` (nullable), `major`, `status` (`pending`, `approved`, `declined`), `member_id` (nullable fk, set on approval), `created_at`, `decided_at` (nullable), `decided_by` (nullable) | Requests never touch `members` until approved, so junk cannot reach the roster or create a secret. One pending request per email (partial unique index) |
| `member_secrets` | `member_id` (pk, fk), `secret` (bytea) | Separate so `members` is safe to expose to its owner |
| `partners` | `id`, `name`, `category` (nullable), `link_token_hash` (unique), `link_fingerprint` (generated: first 12 hex of the hash), `active`, `created_at` | Only the SHA-256 of the link token is stored. Clients can read the fingerprint, never the hash |
| `rewards` | `id`, `partner_id`, `title`, `terms` (`text[]`, one chip each), `type` (default `flat_discount`), `active` | `type` exists so one-time rewards need no migration |
| `reward_tiers` | `reward_id` (fk), `min_spend` (`numeric(10,2)`, inclusive), `discount_percent` (1–100); pk (`reward_id`, `min_spend`) | Discount by bill: "10% under $20, 15% from $20" is (0, 10), (20, 15). A flat discount is one tier from 0. Visible exactly when its reward is |
| `redemptions` | `id`, `member_id` (nullable), `partner_id`, `reward_id` (nullable), `created_at`, `method` (`scan`, `manual`, `self_reported`), `result` (`valid`, `expired_code`, `inactive_member`, `unrecognised`), `bill_amount` (nullable), `bill_reported_at` (nullable), `link_fingerprint` (null only for self-reports) | Rejected scans are rows too. `link_fingerprint` records which partner link performed the scan, so it survives the link being replaced |
| `admins` | `auth_user_id` (pk) | Membership in this table is the admin role |

Enums: `member_level` is `undergrad`, `grad`, `alumni`. `institution` is `utsg`, `utm`, `utsc`, `tmu`, `york`, `ocad`, `george_brown`, `humber`, `seneca`, `centennial`, `other`; `institution_other` holds the name, required exactly when `institution = 'other'` (check constraint). A new institution is a migration adding an enum value.

## Row-level security

| Table | Member (signed in) | Anonymous (scanner) | Admin |
| --- | --- | --- | --- |
| `members` | Select own row | None | All |
| `member_secrets` | Select own row | None | None from the client |
| `partners` | Select `id`, `name`, `category` of active partners, and of any partner in their own redemptions | None | All |
| `rewards` | Select active, and any reward in their own redemptions (history keeps retired ones) | None | All |
| `reward_tiers` | Select where the reward is visible | None | All |
| `redemptions` | Select own rows | None | Select all |
| `admins` | None | None | Select |
| `membership_requests` | None | None (writes only through `request_membership`) | Select all. Changes only through `decline_membership_request` and `invite-member` |

No role has insert, update or delete on `redemptions` from the client. Deleting goes through functions only: `undo_self_report` and `delete_self_report` for a member's own self-reports, `delete_redemption` for an admin.

## Functions

All are `security definer` with a fixed `search_path`.

| Function | Caller | Does |
| --- | --- | --- |
| `verify_scan(p_code, p_partner_token)` | Scanner (anon) | Hashes the token and finds the active partner. Parses the code, checks the signature across three windows, then member status and expiry. Inserts one `redemptions` row with the result. Returns `{result, member_name, reward_title, repeat}` |
| `lookup_member(p_member_code, p_partner_token)` | Scanner (anon) | Manual fallback. Same checks minus the signature. Logs `method = manual`. Limited to 10 calls per partner per minute |
| `self_report(p_partner_id)` | Member | Inserts a `self_reported`, `valid` row for the caller's own member. Not capped. Returns the redemption id |
| `undo_self_report(p_redemption_id)` | Member | Deletes the row if it is the caller's, is `self_reported`, and is under 10 minutes old |
| `delete_self_report(p_redemption_id)` | Member | Deletes the caller's own `self_reported` row, at any age: Remove on the bill screen when it is opened from history, where Undo would be. Scans and manual lookups are refused |
| `report_bill(p_redemption_id, p_amount)` | Member | Sets `bill_amount` on the caller's own redemption |
| `create_partner_link(p_partner_id)` | Admin | Generates a random token, stores its hash (replacing any old one, which revokes it), returns the raw token once |
| `scanner_partner(p_partner_token)` | Scanner (anon) | Returns the partner's name for a live link, or raises like `verify_scan` for a bad or revoked one. Logs nothing. Lets the scanner show whose it is and say "ask for a new link" on load |
| `revoke_partner_link(p_partner_id)` | Admin | Clears the link hash: the old link stops working and none replaces it until one is generated |
| `save_partner(p_partner_id, p_name, p_category, p_title, p_terms, p_tiers)` | Admin | Creates or edits a partner and its reward in one transaction. A changed reward is retired and replaced, never edited, so past redemptions keep theirs. `p_title` is built from the tiers by the admin screen |
| `delete_member(p_member_id)` | Admin | Deletes a member with no redemptions, and their sign-in account unless it is an admin's, and returns `deleted`. Deleting the account releases the Google account they connected, which can only belong to one user, so they can join again. A member with redemptions is kept, so the log still names them: their `expires_at` is set to now (if later) and it returns `expired` |
| `save_setup_details(p_full_name, p_preferred_name, p_level, p_institution, p_institution_other, p_major, p_marketing_opt_in)` | Member (invited) | Sets the caller's own details while `invited`. Opting in stamps `marketing_consent_at` with the time; opting out clears it |
| `complete_setup()` | Member (invited) | `invited` → `active` for the caller, only once Google is linked and `full_name`, `level`, `institution` (and `institution_other` when other) and `major` are set |
| `request_membership(p_email, p_full_name, p_level, p_institution, p_institution_other, p_major)` | Applicant (anon) | Trims and lowercases the email and validates every field. Inserts a `pending` request unless the address is already a member or already pending. Returns `requested`, `renewal` (stored as a renewal of an expired membership), `pending`, `invited` (on the roster, setup not finished), `member` (current) or `deactivated` (an admin deactivated them: nothing stored, they contact an organiser), so the form can tell the applicant; this does confirm whether an address is on the roster. Refused past 30 new requests in 10 minutes across all callers |
| `private.pending_digest(p_now)`, `private.send_pending_digest(p_now)` | pg_cron only | The daily pending-requests email (A7). The first composes it (null outside Toronto's 18:00 hour or with nothing pending); the second sends it through Resend's HTTP API with `pg_net`. Not reachable from any client |
| `delete_redemption(p_redemption_id)` | Admin | Deletes one log entry, any kind, for good (counts, export and the member's history with it). The only write on `redemptions` an admin has |
| `delete_partner(p_partner_id)` | Admin | Deletes a partner nobody has redeemed at, with its rewards, and returns `deleted`. One with redemptions is kept, so the log still names it, and deactivated instead (`active = false`: off /rewards, its scanner link stops verifying); returns `deactivated` |
| `academic_year_end(p_now)` | Service role (invite-member) | The default end of an approved member's term: valid to the next 1 May in Toronto, stored as midnight starting 2 May |
| `decline_membership_request(p_request_id)` | Admin | `pending` → `declined`, stamps `decided_at` and `decided_by`. Sends nothing |

`verify_scan` rules:

- Unknown or inactive partner token: raise an error. Do not log.
- A valid scan for the same member and partner within 60 seconds of the last valid one returns `valid` with `repeat = true` and does not insert a second row.
- Never return the member's email, secret or member id. Name and reward title only.

## Auth

**Members**

0. Or an applicant asks first. `/join` calls `request_membership`, which stores a `pending` request and creates no account. An admin approves it on `/admin`: the page calls `invite-member` with the request id instead of a name and email. The function reads the request with the service role, refuses unless it is still `pending`, creates the member with the request's name and details, valid to the next 1 May (`academic_year_end`), sends the invite as in step 1, then marks the request `approved` with its `member_id`. The rest is the same as an admin-added member. A renewal request (`renewal`, naming its `member_id` from the start) is approved the same way, but `invite-member` renews that member in place instead: active, valid to the next 1 May, their new details, and no email, since they already have an account.
1. An admin adds a member. The `invite-member` Edge Function creates the `members` row (`invited`) and sends the Supabase invite email. A trigger on `members` generates the secret, so the secret never passes through the function and every insert path gets one.
2. The link opens `/setup`, signed in. Clicking it confirms the email, which binds the row (`auth_user_id`) by a trigger, so `/setup` can read it under RLS. The member confirms their name and details, prefilled from the request when there was one (`save_setup_details`, saved before the redirect), then connects Google with `linkIdentity`. Back on `/setup`, `complete_setup` makes the row `active`; it refuses unless a Google identity is linked. Both functions act only on the caller's own `invited` row, so setup can never reactivate a deactivated member.
3. Signups are disabled in Supabase Auth: accounts exist only through invites. A membership request is not an account; only approval makes one. Later sign-ins use `/login` with Google. A sign-in that matches no member row shows "not a member yet" and nothing else.
4. No emailed sign-in link and no passwords: setup cannot finish without Google, so every active member can use it. A member who loses their Google account asks an organiser.

Identity linking needs manual linking enabled in the Supabase auth settings. Check the current Supabase docs for `linkIdentity` before building `/setup`.

Sessions persist. The card must open without a login screen on return visits.

**Partners**

The scanner link is `/scan#<token>`. The token is in the fragment so it does not reach server logs. On first open the page stores it in `localStorage` and strips it from the URL. Every function call sends it. A page with no stored token shows "ask for a new link".

**Admins**

Google sign-in plus a row in `admins`. The first admin is seeded by a migration (`…_first_admin.sql`): a trigger grants admin to one fixed address once its account has a confirmed email. Later admins are added by an existing admin.

Signups are disabled, so on a fresh hosted project nothing creates that first account: there is no admin yet to invite anyone. Create it once with the Admin API, with a confirmed email and no password (Supabase dashboard → Authentication → Add user, or `POST /auth/v1/admin/users` with `{"email": …, "email_confirm": true}` and the service role key). The trigger makes it admin, and the first Google sign-in with that address links to it. Locally, `seed.sql` does this for `admin@uttsa.test`.

## Front end

| Route | Purpose |
| --- | --- |
| `/` | Member card: name, member code, rotating QR, state, "Redeemed" button |
| `/bill/:id` | Post-scan and post-self-report bill prompt, with skip, and undo for self-reports |
| `/rewards` | Partners, offers, terms |
| `/profile` | Name, email and sign-out, then own redemptions with a prompt on any that lack a bill amount |
| `/join` | Public membership request form, then the "email when approved" message. A signed-in member whose membership expired gets it as a renewal: their email fixed, their details prefilled. The inactive card and a prompt on `/profile` link here for an expired membership; for a deactivated one they offer Contact organisers instead (`remedyFor`, src/lib/cardState.ts) |
| `/setup`, `/login` | Account setup (name and details, then Google) and sign-in. `/login` links to `/join` |
| `/scan` | Partner scanner, verdict, manual lookup |
| `/admin` | Membership requests, add members (single and CSV), partner links, dashboard, CSV export |

- **Card:** fetch the secret once after sign-in and keep it on the device. Recompute the QR on a timer aligned to the 30-second boundary. Generate with the `qrcode` package. Dark on white with a quiet zone.
- **Scanner:** use the `qr-scanner` package, not the browser `BarcodeDetector`, which is not dependable on iPhones. Camera starts on load. The verdict is full screen and returns to scanning after a few seconds or a tap.
- **Live prompt:** the card subscribes to Realtime inserts on its own `redemptions`. A new `valid` `scan` row navigates to `/bill/:id`. With no connection, the prompt appears in history later.
- **Offline (P1):** the service worker caches the app shell. The card needs only the stored secret and the clock.

## Admin for the sprint

Partners and rewards are created and edited on `/admin` (the Admin Partners screen, gate 4). The `/admin` page also does what the table editor cannot:

- Membership requests: pending ones with their details; Approve (through `invite-member`) and Decline (`decline_membership_request`)
- Add members, which must go through `invite-member`
- Per member, in a details panel opened from their row: what they gave on joining (preferred name, status, institution, major, marketing consent), rename, deactivate or reactivate, renew (a new valid-to date) and delete (`delete_member`). Rename, status and renew are plain updates under `members_update_admin`
- Generate and revoke partner links
- Per partner: deactivate or reactivate (a plain update of `active` under `partners_update_admin`) and delete (`delete_partner`). The panel's "Member sees" preview is the member's own Rewards item, fed the draft
- Dashboard from SQL views: `v_partner_summary` (valid redemptions by method, unique members, bills reported, mean bill) and `v_weekly` (valid redemptions per week per partner)
- CSV export of `redemptions`, and Delete per log entry (`delete_redemption`), confirmed in place
- The roster shows each member's details from joining or setup: preferred name, status, institution, major, and when they opted in to marketing email

**Pending-requests email (A7).** `pg_cron` runs `private.send_pending_digest()` hourly (`pending-requests-digest`); it sends only in Toronto's 18:00 hour, so it stays at 6 pm across daylight saving, and only if a request is pending. It posts to Resend's API with `pg_net`, not through an Edge Function, so `invite-member` stays the only one. Its settings are Supabase Vault secrets; nothing is sent until the key and sender are set. Once per environment, in the SQL editor:

```sql
select vault.create_secret('re_…', 'resend_api_key');                 -- a Resend API key with send access
select vault.create_secret('UTTSA <noreply@…>', 'digest_from');      -- a sender on the Resend-verified domain
select vault.create_secret('https://…', 'app_url');                  -- optional: puts a link to /admin/requests in the email
```

`digest_recipient` is set by the migration to thaisa.uoft@gmail.com. To change it: `select vault.update_secret((select id from vault.secrets where name = 'digest_recipient'), 'new@…');`. Each send's reply from Resend is in `net._http_response`.

Estimated member spend per partner (P1):

$$\hat{T} = N \cdot \bar{x}, \qquad \operatorname{SE}(\hat{T}) = N \cdot \frac{s}{\sqrt{n}}$$

where $N$ is valid redemptions, $n$ the number with a bill amount, and $\bar{x}$, $s$ their mean and standard deviation. Always show $n$ and the response rate $n/N$ beside the estimate.

## Portability to the portal

- `members` and Supabase Auth are the pieces the portal will reuse. Keep rewards-specific columns out of `members`. The detail columns and `membership_requests` are membership data, not rewards data, so they belong to the portable half.
- Put rewards tables and functions in their own migration files so they read as one module.
