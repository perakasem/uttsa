# Copy review

Target tone: formal, concise and plain, in the style of Wealthsimple. Keep fluff, jargon and conversational phrasing to a minimum without making the copy stiff.

Scope: every user-facing string in `src/`, the invite and magic-link email templates in `supabase/templates/`, and `index.html`. Most of the copy is already short and plain. The problems are a few spots where the tone gets chatty, inconsistent naming and capitalisation, and one broken string.

## Broken

- **`src/routes/Join.tsx:115`** (the confirmation after a renewal request): the text reads "Once **an a** team member approves your renewal, your card will ⏎ again". It has a duplicated article, the verb is missing ("will … again"), and a line break plus extra spaces have ended up inside the string. "Your membership with {address} is expired" is also awkward.

## Inconsistencies

- **organiser vs. organizer:** `Profile.tsx:149` ("Contact the organizers") and `AdminSignIn.tsx:58` ("organizers only") use the American spelling. Everywhere else uses "organiser".
- **Who approves:** `Join.tsx:111,115` says "a team member" and `Join.tsx:159` says "team approval". Elsewhere it's "a UTTSA organiser".
- **Joining has several names:** "Register for a membership" (`Login.tsx:254`), "Registration Submitted" (`Join.tsx:110`), "Join UTTSA" and "Ask to join" / "Ask to renew" (`Join.tsx:155,245`). Pick one, e.g. "Request membership" / "Request renewal".
- **Title Case mixed with sentence case:** "Registration Submitted", "Renewal Submitted", "Awaiting Approval" (`Join.tsx:110–119`) sit next to "You're already approved". Also "Your UTTSA Card" (`Login.tsx:178`), "Available Rewards" (`Rewards.tsx:25`) and "Rewards Admin" / "Sign in to Admin" (`AdminLayout.tsx:148`, `AdminSignIn.tsx:45`). The rest of the app uses sentence case.
- **The partner privacy note exists twice in different wording:** `Join.tsx:222` ("No other information is shared to third parties without prior notice and consent", which reads like legalese and uses "shared to") and `Setup.tsx:199`. Use one line for both, e.g. "Partners see only your full name. We don't share anything else without your consent."

## Conversational or fluffy

| Where | Current | Problem |
|---|---|---|
| `Card.tsx:79` | "Got the discount without a scan?" | Casual. Something like "Redeemed without a scan?" |
| `Card.tsx:217` | "A quick ask after each scan" | Chatty heading |
| `Card.tsx:220` | "…This takes a second, is shared in aggregate, and helps us negotiate better discounts." | "Takes a second" is filler. "Shared in aggregate" doesn't say who it's shared with. |
| `Bill.tsx:180` | "Reporting how much you spent **helps us keep these discounts possible.**" | "Keep possible" is awkward, and it repeats the Card explainer in different words. Use one reason for both. |
| `Profile.tsx:72` | "Something not working? Feedback →" | Question-style hook |
| `Profile.tsx:175–181` | "Tell us what you think" / "Something not working? A partner you would like to see? Take one minute to help us improve this platform." | Stacked rhetorical questions, "take one minute", "this platform". Something like "Report a problem or suggest a partner." |
| `Join.tsx:101` | "We're getting a lot of requests." | Casual. "Too many requests. Try again in a few minutes." |
| `Join.tsx:159` | "Submissions are manually reviewed and members are subject to team approval." | Says the same thing twice. "An organiser reviews each request." |
| `Join.tsx:158` | "Review your details for renewal." | Stiff. "Confirm your details to renew." |
| `Join.tsx:229` | "That email is already a member" | An email can't be a member. "This email belongs to a member." |
| `Login.tsx:252` | "Not a member yet" (heading of an error) | Reads as a sales prompt, but it's a rejection. "This Google account isn't a member." |
| `Card.tsx:439` | "You cannot access rewards at this time." | Stiff ("at this time"), and with "No active code" and "Code paused" the card says the same thing three times |
| `Profile.tsx:148` | fallback "It ended on its last valid day" | Says nothing. Drop the clause when there's no date. |
| `Rewards.tsx:62` | "Tap to view details." | Instructional filler |
| `invite.html` / `magic_link.html` preheader | "One short setup and your membership card is ready." | Marketing tone |

## Admin side (lower priority)

- `AdminMembers.tsx:241`: "Adding emails their setup link straight away." It's easy to read "Adding emails" as a noun phrase, and "straight away" is casual. Something like "New members receive their setup link immediately."
- `AdminMembers.tsx:277`: "Adding many?" is chatty. "Bulk import" would do.
- `AdminRequests.tsx:121`: "Their setup email is on its way." Simpler: "Setup email sent."
- `AdminPartners.tsx:366`: "Short chips. Members read these at a glance." "Chips" is developer jargon.
- `AdminPartners.tsx:266–267`: "One-time reward (later)" and "Limited use (later)" show roadmap placeholders in the UI.
- `AdminSignIn.tsx:37`: "Members, partners and every redemption, in one place." This is tagline copy.
- `AdminLog.tsx:306`: "Export failed, retry" is a comma splice. Use "Export failed. Try again" to match the rest.
- `PartnerLink.tsx:72`: "Camera permission is the only step." A little chatty, but acceptable.

## Minor

- Contractions are mixed with formal forms: "cannot" (`Card.tsx:439`) and "does not exist" (`NotFound.tsx:5`) sit among contractions everywhere else.
- `magic_link.html` is identical to `invite.html`, including "You've been added as a UTTSA member". If magic links are ever sent to existing members (for example a re-sent setup link), that wording will be wrong.

The scanner, error states, admin tables and validation messages read well and need no changes.
