import { describe, expect, it } from 'vitest'

import { savedThisYear, savingCents } from './savings'

const flat10 = [{ min_spend: 0, discount_percent: 10 }]
const tiered = [
  { min_spend: 0, discount_percent: 10 },
  { min_spend: 20, discount_percent: 15 },
]

describe('savingCents', () => {
  it('takes the flat discount off the bill', () => {
    expect(savingCents(36.8, flat10)).toBe(368)
  })

  it('uses the highest tier the bill reaches', () => {
    expect(savingCents(19.99, tiered)).toBe(200)
    expect(savingCents(20, tiered)).toBe(300)
    expect(savingCents(40, tiered)).toBe(600)
  })

  it('rounds to the nearest cent', () => {
    // 15% of $10.05 is 150.75 cents.
    expect(savingCents(10.05, [{ min_spend: 0, discount_percent: 15 }])).toBe(151)
  })

  it('is nothing when no tier is reached, or there are none', () => {
    expect(savingCents(10, [{ min_spend: 30, discount_percent: 20 }])).toBe(0)
    expect(savingCents(10, [])).toBe(0)
  })
})

describe('savedThisYear', () => {
  const now = new Date(2026, 9, 11)
  const at = (y: number, m: number) => new Date(y, m, 15).toISOString()

  it('sums this year, counts missing bills, and skips other years', () => {
    const result = savedThisYear(
      [
        { createdAt: at(2026, 9), billAmount: 36.8, tiers: flat10 },
        { createdAt: at(2026, 1), billAmount: 40, tiers: tiered },
        { createdAt: at(2026, 3), billAmount: null, tiers: flat10 },
        { createdAt: at(2025, 11), billAmount: 100, tiers: flat10 },
      ],
      now,
    )
    expect(result).toEqual({ year: 2026, cents: 968, missing: 1, redemptions: 3 })
  })

  it('adds cents without float drift', () => {
    const rows = Array.from({ length: 10 }, () => ({ createdAt: at(2026, 5), billAmount: 1, tiers: flat10 }))
    expect(savedThisYear(rows, now).cents).toBe(100)
  })
})
