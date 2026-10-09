import { describe, expect, it } from 'vitest'

import { formatAmount, parseAmount } from './money'

describe('parseAmount', () => {
  it('takes what people type for a bill', () => {
    expect(parseAmount('36.80')).toBe('36.80')
    expect(parseAmount('36.8')).toBe('36.80')
    expect(parseAmount('36')).toBe('36.00')
    expect(parseAmount(' $1,204.5 ')).toBe('1204.50')
    expect(parseAmount('.5')).toBe('0.50')
    expect(parseAmount('007.25')).toBe('7.25')
  })

  it('refuses what the server would', () => {
    for (const bad of ['', '0', '0.00', '-5', '12.345', 'abc', '1e3', '123456789', '12.', '$']) {
      expect(parseAmount(bad), bad).toBeNull()
    }
  })
})

describe('formatAmount', () => {
  it('shows dollars and cents', () => {
    expect(formatAmount(36.8)).toBe('$36.80')
    expect(formatAmount(1204.5)).toBe('$1,204.50')
  })
})
