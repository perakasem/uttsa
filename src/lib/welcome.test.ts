import { describe, expect, it } from 'vitest'

import { markWelcome, takeRenewalWelcome, takeWelcome } from './welcome'

describe('welcome', () => {
  it('is taken once after setup marks it, and not before', () => {
    expect(takeWelcome()).toBe(false)
    markWelcome()
    expect(takeWelcome()).toBe(true)
    expect(takeWelcome()).toBe(false)
  })
})

describe('takeRenewalWelcome', () => {
  function memoryStorage() {
    const items = new Map<string, string>()
    return { getItem: (k: string) => items.get(k) ?? null, setItem: (k: string, v: string) => void items.set(k, v) }
  }

  it('never for a member who was never renewed', () => {
    expect(takeRenewalWelcome({ id: 'm', renewed_at: null }, memoryStorage())).toBe(false)
  })

  const now = Date.parse('2026-10-13T09:00:00Z')

  it('once per renewal, and again for the next one', () => {
    const storage = memoryStorage()
    const first = { id: 'm', renewed_at: '2026-10-12T20:00:00Z' }
    expect(takeRenewalWelcome(first, storage, now)).toBe(true)
    expect(takeRenewalWelcome(first, storage, now)).toBe(false)
    const next = { id: 'm', renewed_at: '2027-05-03T15:00:00Z' }
    expect(takeRenewalWelcome(next, storage, Date.parse('2027-05-04T09:00:00Z'))).toBe(true)
  })

  it('not for a renewal more than two weeks old, as on a new phone', () => {
    expect(takeRenewalWelcome({ id: 'm', renewed_at: '2026-09-01T00:00:00Z' }, memoryStorage(), now)).toBe(false)
  })

  it('not at all where nothing can be stored, rather than every time', () => {
    const broken = {
      getItem: () => null,
      setItem: () => {
        throw new Error('quota')
      },
    }
    expect(takeRenewalWelcome({ id: 'm', renewed_at: '2026-10-12T20:00:00Z' }, broken, now)).toBe(false)
  })
})
