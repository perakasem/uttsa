/* How a reward reads on the Rewards list (M3). Discounts are tiered by bill (see the
 * reward_details migration): a flat discount is one tier from $0. */

export type Tier = { min_spend: number; discount_percent: number }

export type Offer = {
  /** The large figure: "10%", or "10–15%" when tiers differ. Null with no tiers. */
  headline: string | null
  /** One phrase per tier, lowest first: "10% under $20", "15% from $20". Empty for a flat
   *  discount, which the headline already says in full. */
  tiers: string[]
}

export function offer(tiers: Tier[]): Offer {
  const sorted = [...tiers].sort((a, b) => a.min_spend - b.min_spend)
  if (sorted.length === 0) return { headline: null, tiers: [] }

  const percents = sorted.map((t) => t.discount_percent)
  const low = Math.min(...percents)
  const high = Math.max(...percents)
  const headline = low === high ? `${low}%` : `${low}–${high}%`

  const flat = sorted.length === 1 && sorted[0]!.min_spend === 0
  if (flat) return { headline, tiers: [] }

  return {
    headline,
    tiers: sorted.map((tier, i) => {
      const next = sorted[i + 1]
      if (tier.min_spend === 0 && next) return `${tier.discount_percent}% under ${dollars(next.min_spend)}`
      return `${tier.discount_percent}% from ${dollars(tier.min_spend)}`
    }),
  }
}

/* The reward's title: what the scanner shows under "Apply" (verify_scan's reward_title).
 * Built from the tiers when an admin saves, so the till always sees the whole rule:
 * "10% off", or "10% under $20, 15% from $20". */
export function rewardTitle(tiers: Tier[]): string {
  const { headline, tiers: phrases } = offer(tiers)
  if (!headline) return ''
  return phrases.length === 0 ? `${headline} off` : phrases.join(', ')
}

/* "Lunas" -> "L", "Soi 7 Noodle Bar" -> "S7". */
export function initials(name: string): string {
  return name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => word[0]!.toUpperCase())
    .join('')
}

/* CAD, whole dollars when there are no cents: "$20", "$19.50". */
function dollars(amount: number): string {
  return new Intl.NumberFormat('en-CA', {
    style: 'currency',
    currency: 'CAD',
    currencyDisplay: 'narrowSymbol',
    minimumFractionDigits: Number.isInteger(amount) ? 0 : 2,
  }).format(amount)
}
