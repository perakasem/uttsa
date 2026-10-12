import type { Redemption } from './api/redemptions'
import type { Tier } from './offer'

/* What a member saved (History, not designed). A bill is the total before the discount
 * ("Total before discount, CAD" on the bill screen), and a redemption keeps the reward it
 * was made under (save_partner retires a changed reward rather than editing it), so the
 * saving is the bill times the tier that bill reached. Counted in whole cents, so no float
 * rounding builds up across a year of redemptions (CLAUDE.md "Money"). */

/** The saving on one bill, in cents, at the highest tier the bill reaches; 0 if it reaches none. */
export function savingCents(bill: number, tiers: Tier[]): number {
  const billCents = Math.round(bill * 100)
  const reached = tiers.filter((t) => Math.round(t.min_spend * 100) <= billCents)
  if (reached.length === 0) return 0
  const tier = reached.reduce((a, b) => (b.min_spend > a.min_spend ? b : a))
  return Math.round((billCents * tier.discount_percent) / 100)
}

export type YearSavings = {
  year: number
  /** Total saved on this year's redemptions that have a bill. */
  cents: number
  /** This year's redemptions with no bill yet: their savings are not in the total. */
  missing: number
  /** This year's redemptions, with or without a bill. */
  redemptions: number
}

/** The calendar year `now` falls in, as History's month headings count years. */
export function savedThisYear(rows: Pick<Redemption, 'createdAt' | 'billAmount' | 'tiers'>[], now: Date): YearSavings {
  const year = now.getFullYear()
  let cents = 0
  let missing = 0
  let redemptions = 0
  for (const r of rows) {
    if (new Date(r.createdAt).getFullYear() !== year) continue
    redemptions++
    if (r.billAmount === null) missing++
    else cents += savingCents(r.billAmount, r.tiers)
  }
  return { year, cents, missing, redemptions }
}
