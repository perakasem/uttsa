# Build plan

Seven gates, in order. Gate 7 was added after P0 acceptance passed (PRD M7, A6). At each gate: run the checks, report pass or fail for each, list anything under "Needs design", and stop until told to continue.

## Gate 0: Scaffold

- Vite + React + TypeScript app with PWA plugin and the routes from ARCHITECTURE as empty pages
- Supabase project linked, local stack running, typed client in `src/lib/supabase.ts`
- `src/styles/tokens.css` holding every colour, type, spacing and radius value. Use neutral placeholders if `docs/design/` is empty

Checks

- [ ] `npm run dev`, `npm test` and `npm run build` all succeed
- [ ] `supabase db reset` runs clean
- [ ] No colour, font size or spacing value appears outside `tokens.css`

## Gate 1: Schema and functions

No UI in this gate.

- Migrations for all tables, row-level security, and the six functions
- Seed: one admin, two partners with a reward each, three members (active, inactive, expired)
- `src/lib/code.ts` with unit tests, sharing test vectors with the database tests

Checks (database tests)

- [ ] A code for the current window returns `valid` and inserts one row
- [ ] A code from the previous window returns `valid`; one from four windows ago returns `expired_code`
- [ ] A code with a wrong signature returns `unrecognised`
- [ ] An inactive member and an expired member return `inactive_member`
- [ ] A second valid scan within 60 seconds returns `repeat = true` and inserts nothing
- [ ] A bad partner token raises an error and logs nothing
- [ ] `lookup_member` logs `method = manual` and is refused past 10 calls a minute
- [ ] `self_report`, `undo_self_report` and `report_bill` work for the owner and fail for another member
- [ ] A member cannot select another member's row, secret or redemptions
- [ ] An anonymous client cannot select from any table
- [ ] The TypeScript and SQL signatures match on the shared test vectors

## Gate 2: Member setup and sign-in

- `invite-member` Edge Function and the "add member" form on `/admin`
- `/setup`: confirm details, connect Google
- `/login`: Google
- Session persistence and route guards

Checks

- [ ] An admin adds a member and the invite email arrives
- [ ] The link leads through setup to `/` with the member `active`
- [ ] Sign out, then sign in with Google, lands on `/`
- [ ] A Google account with no member row sees "not a member yet"
- [ ] Reloading the app the next day opens `/` with no login screen

## Gate 3: Card

- `/` with name, member code, rotating QR, active and inactive states
- `/rewards`

Checks

- [ ] The QR changes on each 30-second boundary
- [ ] Pasting the QR's text into a `verify_scan` call returns `valid`
- [ ] An inactive member sees the inactive state and no QR
- [ ] The card matches the reference screen, or is listed under "Needs design"

If rotation is not passing here, apply the cut line in ARCHITECTURE and move on.

## Gate 4: Scanner

- Admin Partners on `/admin`: create and edit partners and their reward (A2), matching `docs/design/screens/AdminPartners.dc.html`
- `create_partner_link` on `/admin`
- `/scan`: token capture, camera, verdict states, manual lookup

Checks, on two real phones

- [ ] Opening a partner link shows a live camera with no further taps beyond the permission prompt
- [ ] Scanning a live card shows `valid` with the member's name and reward in under 2 seconds
- [ ] A screenshot of the card scanned 2 minutes later shows `expired`
- [ ] A deactivated member shows `inactive`
- [ ] Manual lookup by member code works
- [ ] Generating a new link makes the old one stop working
- [ ] An admin creates a partner with a reward on `/admin`, and it appears in a member's `/rewards`
- [ ] Reopening `/scan` the next day goes straight to the camera

## Gate 5: History, self-report, bill prompt

- `/history`
- "Redeemed" button: partner picker, `self_report`, then `/bill/:id`
- `/bill/:id`: amount, the one-line reason, skip, and undo for self-reports
- Realtime: a valid scan moves the card to `/bill/:id`
- Onboarding popup explaining the bill prompt, shown once

Checks

- [ ] A scan on the partner phone moves the member phone to the bill screen within 2 seconds
- [ ] Entering an amount saves it; skipping leaves a prompt in history
- [ ] "Redeemed" logs a `self_reported` row and opens the bill screen
- [ ] Undo removes that row
- [ ] The scan from Gate 4 appears in history

## Gate 6: Dashboard and export

- Views `v_partner_summary` and `v_weekly`
- `/admin` dashboard, with scanned, manual and self-reported counts shown separately
- CSV export of `redemptions`
- CSV import for members

Checks

- [ ] Counts match the redemptions made during Gates 4 and 5, against the right partners
- [ ] Self-reported redemptions are not mixed into the scanned count
- [ ] The export contains every row, including rejected scans
- [ ] A 10-row CSV import creates 10 invited members and sends 10 emails
- [ ] A non-admin Google account cannot open `/admin`

## Gate 7: Membership requests and setup details

Database first, as gate 1: functions and their tests before any screen calls them.

- Migration: `member_level` and `institution` enums, the detail columns on `members`, `membership_requests` with its RLS, `request_membership`, `decline_membership_request`, the new `save_setup_details` signature, and `complete_setup` requiring the details
- `invite-member` accepts a request id and approves it
- `/join`: the request form and its confirmation
- `/setup`: name and details (prefilled from a request), marketing opt-in, then Google
- `/admin`: the Requests list with Approve and Decline
- `/login` links to `/join`

Checks (database tests)

- [x] `request_membership` stores a `pending` request with a trimmed, lowercased email and creates no member and no auth user
- [x] It returns `requested` for a new address, and `pending`, `invited` or `member` (storing nothing new) for one already waiting or on the roster
- [x] It rejects a bad email, a blank name or major, and `other` without a name (or a name without `other`)
- [x] It is refused past 30 requests in 10 minutes
- [x] Anonymous and member callers cannot select, insert, update or delete `membership_requests` directly
- [x] Approving through `invite-member` creates an `invited` member carrying the request's details, valid to the next 1 May, sends the invite, and marks the request `approved` with its `member_id`
- [x] Approving a request that is not `pending` creates and sends nothing
- [x] An expired member's request is stored as a renewal; approving it renews them in place (active, valid to 1 May, new details) and sends nothing
- [x] A deactivated member's request stores nothing and answers `deactivated`
- [x] `decline_membership_request` declines a pending request and refuses members and anonymous callers
- [x] `save_setup_details` saves every field; opting in stamps `marketing_consent_at`, opting out clears it
- [x] `complete_setup` refuses until the required details are set, even with Google linked
- [x] The pending-requests email says how many at 6 pm Toronto (summer and winter), in the singular for one, and nothing at other hours or with none pending
- [x] It sends nothing without a Resend key and sender, and no client can call it
- [ ] In production, with the Vault secrets set, the email arrives at 6 pm on a day with a pending request

Checks (end to end)

- [x] The PRD's membership request acceptance checks pass on a phone
- [x] `/join`, the setup details and the Requests list match a reference screen, or are listed under "Needs design"

## After P0

Run the full acceptance list in the PRD once more, end to end. Only then, in this order:

1. Offline card (M5)
2. Partner monthly spend confirmation (P6)
3. Spend estimate on the dashboard (L4)
4. Partner-facing counts (L3)
