# UTTSA Membership Rewards — design handoff

Read this first, then `PRD.txt`, then the screens.

## Source of truth

1. **`PRD.txt` defines behaviour.** If a screen and the PRD disagree, the PRD wins.
2. **`screens/` defines the look.** Match layout, type, colour and spacing closely. Copy is close to final.
3. Only the screens in this folder are current. Earlier explorations (a two-step sign-up, password sign-in, staff email invites, a dense admin restyle) were dropped. Do not rebuild them.

## How to read the screen files

Each `screens/*.dc.html` file is one screen from a design canvas. They will **not** render standalone: they load a canvas runtime (`./support.js`) and use template tags (`<x-dc>`, `<sc-for>`, `<sc-if>`, `{{holes}}`). Treat them as reference markup:

- Inline `style="…"` values are the spec: sizes, colours, radii and spacing.
- `<sc-for list="{{x}}">` is a repeated list. The sample rows are in the `renderVals()` script at the bottom of each file.
- `<sc-if>` is a conditional block.
- `href="Other.dc.html"` shows navigation between screens.
- `canvas.json` lists every screen with its title and size.

Rebuild the screens in the app's own stack and components. Do not ship the canvas markup.

## Screen map

| File | Screen | PRD |
|---|---|---|
| `Main.dc.html` | Member card, active (landing screen) | M2, M6 entry |
| `CardInactive.dc.html` | Member card, inactive | M2, A4 |
| `BillPrompt.dc.html` | Post-scan bill prompt | L4 |
| `Rewards.dc.html` | Rewards list | M3 |
| `History.dc.html` | Redemption history, with pending bills | M4, L4 |
| `SelfReport.dc.html` | "Redeemed": pick the partner | M6 |
| `BillSelfReport.dc.html` | Bill prompt after a self-report, with Undo | M6 |
| `VerdictScanning.dc.html` | Partner scanner, camera open | P2, P5 entry |
| `VerdictValid.dc.html` | Verdict: valid | P3, P4 |
| `VerdictInvalid.dc.html` | Verdict: invalid (expired / inactive / unrecognised) | P3 |
| `Dashboard.dc.html` | Admin overview | A5, L1 |
| `AdminMembers.dc.html` | Admin members, with add member and CSV import | A1, A4 |
| `AdminPartners.dc.html` | Admin partners and rewards | A2 |
| `AdminStaff.dc.html` | Admin scanner links (generate, copy, revoke) | A3, P1 |
| `AdminLog.dc.html` | Admin redemption log, with filters and CSV export | L2 |
| `SignupDetails.dc.html` | One-screen account setup from the magic link | M1 |
| `SignIn.dc.html` | Returning member sign-in (Google) | M1 |
| `AdminSignIn.dc.html` | Admin sign-in (Google), with a "not an admin" state | — |

Member and partner screens are 390 × 844 phone frames. Admin screens are fluid desktop pages and must also work at phone width.

## Design tokens

**Colour**
- Off-white ground `#FBF5EE`
- Toronto blue `#07325B`: primary text, primary buttons, card, valid verdict
- Sao Ching Cha red `#C7281A`: brand mark, invalid verdict, destructive actions
- Text greys: `#3D4651` (secondary), `#5A6573` (muted)
- Surfaces: `#FFFFFF` cards, `#F3ECE3` chips, `#EFE8DF` inactive card
- Warning, for flagged or self-reported items: `#8A4B00`
- Scanner background `#101317`

**Type**
- Family: **Switzer** (Fontshare). The canvas shows Instrument Sans only because it could not load Switzer.
- Thai text: Anuphan.
- No monospace anywhere. Numbers use `font-variant-numeric: tabular-nums`.
- Scale used: 92 (verdict word) · 44 (amount, KPIs) · 34 (screen titles) · 32 · 26 (name on card) · 17 · 15–16 (body) · 13–14 · 11–12 (labels; uppercase labels at 0.12em tracking).

**Shape**
- Radii: 24 (member card), 20 (list cards), 14 (buttons), 10–12 (admin inputs and buttons), 999 (chips and pills).
- Touch targets are at least 44px. Primary phone buttons are 56–60px tall.

## Containers: card or grid

Two container languages, chosen by why the person is looking at the list:

- **Card, for choosing.** Separate things where you pick one and act on it. The whole block is one object and one tap. Member card, reward items, the bill call-to-action banner.
- **Swiss grid, for reviewing.** A list read across by sequence, group or total. No container: alignment, warm rules and space hold it together. Actions sit inline as type (Toronto blue, semibold, trailing arrow), never as a chip or box. Expanding or collapsing a section is reading, not acting, so a collapsible heading stays in the grid. History, the year figures, admin tables and logs.

Test: is the person here to pick one item, or to read across many?

One exception: **at most one hero card per screen, for its headline figure.** Profile's hero is the year's saving on a Toronto blue card. It is always there; while bills are missing it ends in a "bills to add" row, so the action sits on the number it completes. State changes what is in a layout, never the layout itself.

Grid rules: hierarchy comes from weight and space, not more containers. Section rules are 1px solid warm (`--color-rule-warm`). Rows within a section are separated by space alone, with no rule. Row heights follow the grid they sit beside.

`History.dc.html` predates this rule and shows history as cards. The built history follows the grid instead.

## Behaviour notes not obvious from a static screen

- **QR code:** black on white with a quiet zone, never styled. A thin bar under it drains over 30 seconds and restarts when the code rotates.
- **Verdicts:** colour, a large icon (tick or cross) and one word, readable at arm's length. Valid shows the member name and the reward to apply. Invalid shows one line of reason plus Scan again and Look up by member ID.
- **Bill prompt:** Skip and Submit are the same size, side by side. Skipping must be as easy as answering.
- **Self-report:** tapping a partner logs the redemption immediately. Undo on the next screen removes it.
- **Admin:** self-reported redemptions are always counted separately from scanned ones.

## Placeholders to replace

- **Google buttons:** the dashed squares need the official Google sign-in button.
- **Sample data:** member names, partners other than Lunas, offers and every number are invented. `<Member Name>` and `<Merchant Name>` mark fields bound to real data.
- **Unfilled values:** `[ADMIN EMAIL]`, `[ORGANISER EMAIL]` and `[PROGRAM]`.

## Not designed yet

These are in the PRD but have no screen. Follow the existing patterns, or ask:

- Manual member-ID lookup on the scanner (P5)
- Onboarding popup explaining the bill prompt (L4)
- Partner monthly spend check-in (P6, P1 priority)
- CSV import preview (A1)
- Sign-out, and error, empty and loading states
- Join form and its confirmation (M7)
- Setup details: preferred name, level, institution, major, marketing opt-in (M1)
- Admin membership requests (A6)
