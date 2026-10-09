import { describe, expect, it } from 'vitest'

import { expiresAtFromValidTo, formatValidTo, validToFromExpiresAt } from './validTo'

describe('expiresAtFromValidTo', () => {
  it('ends at Toronto midnight after the date, in daylight time', () => {
    // EDT is UTC-4: 1 May 00:00 EDT = 1 May 04:00Z
    expect(expiresAtFromValidTo('2027-04-30')).toBe('2027-05-01T04:00:00.000Z')
  })

  it('ends at Toronto midnight after the date, in standard time', () => {
    // EST is UTC-5: 1 Jan 00:00 EST = 1 Jan 05:00Z
    expect(expiresAtFromValidTo('2026-12-31')).toBe('2027-01-01T05:00:00.000Z')
  })

  it('is right on the day before DST begins and the day before it ends', () => {
    // 2027-03-14 is spring-forward: midnight that day is still EST.
    expect(expiresAtFromValidTo('2027-03-13')).toBe('2027-03-14T05:00:00.000Z')
    // 2027-11-07 is fall-back: midnight that day is still EDT.
    expect(expiresAtFromValidTo('2027-11-06')).toBe('2027-11-07T04:00:00.000Z')
  })

  it('rolls over month and year ends', () => {
    expect(expiresAtFromValidTo('2027-02-28')).toBe('2027-03-01T05:00:00.000Z')
  })

  it('treats empty as no end date', () => {
    expect(expiresAtFromValidTo('')).toBeNull()
  })

  it('refuses anything that is not a date', () => {
    expect(() => expiresAtFromValidTo('30/04/2027')).toThrow()
  })
})

describe('validToFromExpiresAt', () => {
  it.each(['2027-04-30', '2026-12-31', '2027-03-13', '2027-11-06', '2028-02-29'])(
    'round-trips %s',
    (date) => {
      expect(validToFromExpiresAt(expiresAtFromValidTo(date)!)).toBe(date)
    },
  )
})

describe('formatValidTo', () => {
  it('reads like the design', () => {
    expect(formatValidTo(expiresAtFromValidTo('2027-04-30'))).toBe('30 Apr 2027')
  })

  it('shows a dash for no end date', () => {
    expect(formatValidTo(null)).toBe('—')
  })
})
