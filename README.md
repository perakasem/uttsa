# UTTSA Rewards

A mobile-first rewards app for the University of Toronto Thai Student Association, used by 50+ members at 5 partner businesses, replacing manual member checks at the counter.

<p align="center">
  <img src="docs/screenshots/landing.png" height="330" alt="Sign-in screen with Continue with Google">
  <img src="docs/screenshots/register.png" height="330" alt="Membership request form">
  <img src="docs/screenshots/card.png" height="330" alt="Member card with a live QR code">
  <img src="docs/screenshots/partner.png" height="330" alt="Rewards list showing a partner's tiered discount">
  <img src="docs/screenshots/profile.png" height="330" alt="Member profile with redemption history">
</p>

## How it works

- People ask to join in the app and an organiser approves them. The emailed invite link opens a one-screen setup; after that, sign-in is Google only.
- Each member gets a QR card. Its code changes every 30 seconds, so a saved screenshot stops working within about a minute.
- Partners verify members from a private scanner link. There are no partner accounts or passwords, and a manual lookup by member ID covers failed scans.
- Every scan is logged, rejected ones included. After a valid scan the member is asked for the bill total, which they can skip.
- Organisers see redemptions per partner and per week, and can export the log as CSV.

## Design notes

- **Codes rotate instead of staying static.** A checksum of the member ID stops forged IDs, but a screenshot of it works forever. The signature is an HMAC over the ID and a 30-second time window; the server accepts one window either side for clock drift.
- **Partners have no accounts.** Till staff should not need training or a password. The scanner link carries a token in the URL fragment, so it stays out of server logs; only its SHA-256 hash is stored, and an organiser can revoke or replace it.
- **Row-level security is on for every table, and no client can write a redemption.** Verification runs in Postgres functions, so the log cannot be forged from a browser, and the scanner only ever receives the member's name and reward.
- **The client and the database sign codes separately** (Web Crypto and pgcrypto), so both are tested against the same independently generated vectors in `tests/vectors/code.json`.
- **Style values live in one file.** `tests/tokens.test.ts` fails if a colour or length literal appears outside `src/styles/tokens.css`, so the design cannot drift one inline value at a time.

## Stack

React + TypeScript (Vite), Supabase (Postgres, Auth, Realtime, one Edge Function), Vitest, installable PWA.

## Run locally

Requires Node and the Supabase CLI's prerequisites (Docker).

```
npm install
cp .env.example .env
supabase start        # then put the anon key from `supabase status` in .env
npm run dev           # http://127.0.0.1:3000
npm test              # unit tests
npm run test:db       # database tests, against the local stack
```

`npm run link admin` prints a one-time sign-in link for the seeded local admin.

## Docs

- [Product requirements](docs/PRD.md)
- [Architecture](docs/ARCHITECTURE.md)
