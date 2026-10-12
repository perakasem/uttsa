# Membership Rewards System: PRD

2026-10-08

## Summary

A web app where members show a rotating digital card and partner businesses verify it in one scan, with every redemption logged. The MVP covers flat member discounts only: the scan answers "is this a current member?" and records that the discount was used.

Three things define success for the sprint:

- A member gets from an emailed link to a working card through one short account setup, with no app store.
- A prospective member asks to join inside the app, and an admin approves them in one tap. No outside form and no CSV round trip.
- A partner gets from opening the app to a verdict in one scan.
- Every redemption lands in a log that admins can count by partner and export.

This is a standalone app. Auth and the member table are kept portable so a future membership portal can adopt them.

## Users and roles

| Role | Who | Needs | Landing screen |
| --- | --- | --- | --- |
| Applicant | Someone not yet on the roster | Ask to join without contacting an organiser | Join form |
| Member | Anyone on the member roster | Show the card, see what it gets them, see what they have used | Card |
| Partner staff | Whoever is at the till | Verify a member in seconds without training | Scanner |
| Admin | Membership organisers | Add members and partners, define rewards, read the numbers | Dashboard |

## MVP scope

P0 ships in the sprint. P1 ships only if P0 passes acceptance with time left.

### Member portal

| ID | Requirement | Priority |
| --- | --- | --- |
| M1 | The emailed magic link opens account setup: confirm name, details and email, then connect a sign-in provider such as Google. No passwords. Later sign-ins use a login page with the same provider. Session persists at least 30 days. Details are: full name (confirmed), preferred name (optional), level (undergrad, grad or alumni), institution, major, and an opt-in to marketing email, off by default. Anything the applicant gave in M7 is prefilled. | P0 |
| M2 | The card is the first screen after sign-in: name, member ID, rotating code, and a clear active or inactive state. | P0 |
| M3 | Rewards list: each partner, its offer, and any terms. | P0 |
| M4 | Redemption history: date, partner, reward. | P0 |
| M5 | Installable to the home screen, and the card still renders with no connection. | P1 |
| M6 | A "Redeemed" button on the card for when a partner honours the discount without scanning. The member picks the partner, the redemption is logged as self-reported, and the bill screen follows. That screen offers an undo, which removes the self-reported entry. Opened later from history, the same screen offers Remove instead, at any age; scanned and manual redemptions cannot be removed. Self-reports are not capped. | P0 |
| M7 | Request membership: a public form asks for an email to send the setup link to (any address: setup connects whichever Google account they choose), full name, level, institution and major. On submit it says they will get an email to create their account once approved. That email is the same invite an admin-added member gets (M1). Someone whose membership has expired is stored as a renewal request instead, and told so; their inactive card and their profile link them to it. Someone an admin deactivated is told to contact an organiser, and nothing is stored. A current member, one approved but not set up, or one already waiting is told so, and nothing new is stored (revised 2026-10-12: this means the form confirms whether an address is a member). | P0 |

### Partner portal

| ID | Requirement | Priority |
| --- | --- | --- |
| P1 | Link-only access: each partner has a private, revocable link that opens the scanner. No account or password. Session persists on the till device. | P0 |
| P2 | The scanner is the first screen, with the camera already open. | P0 |
| P3 | A scan returns a full-screen verdict: valid with the member's name and the reward to apply, or invalid with a reason (expired code, inactive member, unrecognised). | P0 |
| P4 | A valid scan logs the redemption automatically. No confirm step while rewards are flat discounts. | P0 |
| P5 | Manual fallback: look a member up by ID when a scan fails. Logged as a manual redemption. | P0 |
| P6 | Monthly check-in outside service hours: confirm or correct the estimated member spend. Nothing is typed at the till. | P1 |

### Admin

| ID | Requirement | Priority |
| --- | --- | --- |
| A1 | Add members one at a time or by CSV import. Adding a member sends their magic link. | P0 |
| A2 | Create partners and the reward each one offers. Deactivate a partner to take it off the rewards list, or delete it (one people have redeemed at is deactivated instead, so the log keeps its name). | P0 |
| A3 | Generate and revoke each partner's scanner link. | P0 |
| A4 | Deactivate a member. Their card fails verification on the next scan. | P0 |
| A5 | Redemption dashboard and CSV export (see Logging and analytics). | P0 |
| A6 | Membership requests: a list of pending requests with each applicant's details. Approve sends the invite (as A1), carries the details onto the member, and makes them valid to the next 1 May, the end of the academic year; an admin can renew from the roster as usual. Decline closes the request and sends nothing. | P0 |
| A7 | A daily email at 6 pm Toronto time to the organisers' inbox (thaisa.uoft@gmail.com, changeable without a deploy) saying how many membership requests are pending, sent only when there is at least one. | P0 |

## Card verification and anti-fraud

The card code carries the member ID plus a signature that changes every 30 seconds, and the server checks both on every scan.

$$\text{code} = \text{memberID} \;\Vert\; \operatorname{trunc}\!\Big(\operatorname{HMAC}\big(k_m,\ \lfloor t / 30 \rfloor\big)\Big)$$

Here $k_m$ is a per-member secret and $t$ is Unix time in seconds. A checksum of the ID alone is not enough: it never changes, so it stops forged IDs but a screenshot of it works forever. Time has to be an input to the signature.

| Threat | Handling in MVP |
| --- | --- |
| Guessed or forged member ID | Signature fails without the member's secret |
| Screenshot passed to a non-member | Code expires; server accepts the current window and one either side for clock drift |
| Deactivated or lapsed member | Server checks status on every scan |
| Same code scanned twice in a minute | Logged once; repeats inside a short window are flagged, not blocked |
| Member hands over their unlocked phone | Not solved. Staff see the member's name on the verdict screen |
| Scanner link leaks | Links are revocable and replaceable by an admin |

### Screenshots and offline use

Rotating codes break saved screenshots on purpose, so the replacement has to be just as quick:

- The session persists, so reopening the app lands on the card with no login.
- The secret is stored on the device, so the card keeps rotating with no connection (M5). Only the partner's scanner needs to be online.
- When a member's phone cannot show a card at all, staff use manual lookup (P5).
- When staff honour the discount without scanning, the member taps "Redeemed" (M6).
- Apple and Google Wallet passes are out of scope for the sprint.

### Cut line

If rotation is not working by the midpoint of the sprint, ship a signed static code with the member's name on the verdict screen. The scanner and the verify endpoint stay the same, so rotation can be added later without touching the partner side.

## Logging and analytics

Every scan writes one row, including rejected scans, because rejections are the fraud signal.

| Field | Notes |
| --- | --- |
| Member | Empty when the code was unrecognised |
| Partner and reward | The reward active at that partner at scan time |
| Timestamp | Server time |
| Partner link | Which partner link performed the scan |
| Method | Scan, manual lookup, or self-reported by the member |
| Result | Valid, or the rejection reason |
| Bill amount | Entered by the member on the post-scan screen. Empty in most rows |

| ID | Requirement | Priority |
| --- | --- | --- |
| L1 | Admin dashboard: redemptions per partner, redemptions per week, unique members redeeming. Self-reported redemptions are counted separately from scanned ones. | P0 |
| L2 | CSV export of the raw log. An admin can delete an entry that should not count (a test scan, a mistaken lookup). | P0 |
| L3 | Partners see their own counts. | P1 |
| L4 | After each valid scan, the member's card switches to a post-scan screen asking for the bill, skippable, with one line on why it matters: reported spend is what keeps the discounts negotiable. An onboarding popup explains the same thing once. Unanswered prompts stay available in history. Estimated spend per partner is the sampled average bill × redemption count, shown with its sample size and response rate, for deal renegotiation. | P1 for the estimate; the bill screen itself ships with M6 |

## Friction budget

These paths are requirements, not aspirations. A feature that adds a tap to one of them needs a reason.

| Path | Budget |
| --- | --- |
| Applicant: request to submitted | One form, one submit. No account needed |
| Member, first time: email to working card | Tap the link, complete one setup screen, land on the card |
| Member, returning: open app to card | Zero taps after opening. No typing |
| Partner, first time: link to live scanner | Tap the link, allow the camera once |
| Partner, returning: open app to verdict | One scan, under 5 seconds end to end |
| Verdict readability | Legible at arm's length: colour, one word, member name |

## UI direction

Apple Wallet adjacent: utilitarian, quiet, precise, one object per screen. Boutique brand feel, not a template. Four screens carry the brand: member card, partner verdict, post-scan bill prompt, rewards list. Admin screens stay plain. The QR is dark on light with a clear margin and is not styled.

## Out of scope for the sprint

- One-time and limited-use rewards. Rewards carry a type field from day one so these can be added without a migration.
- Apple and Google Wallet passes.
- Membership payments. Joining is by request, approved by an admin (M7, A6); no one becomes a member without approval.
- An email to declined applicants.
- Members editing their details or marketing preference after setup. They ask an organiser.
- Sending marketing email. The app records consent only.
- Partners editing their own rewards.
- Partner accounts, passwords, and PIN-based redemption.
- Native apps and point-of-sale integration.

## Acceptance criteria

The sprint is done when each of these passes on two real phones, one acting as member and one as partner.

- [x] An admin adds a member, and that member completes setup from the email, reaches their card, then signs out and back in from the login page.
- [x] The code on the card changes every 30 seconds.
- [x] Scanning a live code shows a valid verdict with the member's name, and a log row exists.
- [x] A screenshot of the card scanned 2 minutes later is rejected as expired.
- [x] A deactivated member is rejected as inactive.
- [x] Manual lookup by member ID works and is logged as manual.
- [x] "Redeemed" logs a self-reported redemption, opens the bill screen, and undo removes it.
- [x] The member sees the redemption in their history.
- [x] The admin dashboard shows the count against the right partner, and the CSV export contains the row.
- [x] Both phones reopen straight to the card and the scanner the next day with no login.

Membership requests (M7, A6), added after the checks above passed:

- [x] Someone not on the roster submits the join form and sees the "email when approved" message.
- [x] The request appears for an admin with its details. Approving it sends the invite email.
- [x] The invite leads through setup with the details prefilled, preferred name and marketing choice saved, to the card.
- [x] A declined request sends nothing, and that address cannot sign in.
- [x] Submitting with an address already on the roster, approved but not set up, or already pending says so and creates nothing new.

## Decisions

| # | Decision | Outcome |
| --- | --- | --- |
| 1 | Code format | QR |
| 2 | Partner access | One private, revocable link per business, no accounts |
| 3 | Member intake | Admin single add, CSV import, and in-app requests approved by an admin (revised 2026-10-12; was admin add and CSV only) |
| 4 | Repeat redemptions | Unlimited; rapid repeat scans are flagged, self-reports are uncapped |
| 5 | Bill amount capture | Members after each redemption; partners confirm monthly (P1). Nothing typed at the till |
| 6 | Who sees analytics | Admins only for the sprint |
| 7 | Membership term | Optional expiry date per member |
| 8 | Where it lives | Standalone, with auth and the member table portable to the portal |
| 9 | Member sign-in | Provider only (Google). No passwords |
| 10 | Rotation interval | 30 seconds |
| 11 | Request details | Level, institution and major are asked on the request, so admins can judge eligibility; setup confirms them. Major is free text |
| 12 | Request spam | Rate limit only, no CAPTCHA. Admins decline junk |
