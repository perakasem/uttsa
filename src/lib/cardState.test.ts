import { describe, expect, it } from 'vitest'

import { cardState, remedyFor } from './cardState'

const now = Date.parse('2026-10-09T12:00:00Z')

describe('cardState', () => {
  it('is active for an active member with no end date', () => {
    expect(cardState({ status: 'active', expires_at: null }, now)).toEqual({ kind: 'active' })
  })

  it('is active until the instant of expiry, and lapsed from it', () => {
    const expiresAt = '2026-10-09T12:00:00.001Z'
    expect(cardState({ status: 'active', expires_at: expiresAt }, now).kind).toBe('active')
    expect(cardState({ status: 'active', expires_at: expiresAt }, now + 1)).toEqual({ kind: 'lapsed', expiresAt })
  })

  it('is inactive for a deactivated member', () => {
    expect(cardState({ status: 'inactive', expires_at: null }, now)).toEqual({ kind: 'inactive' })
  })

  it('says lapsed rather than inactive when the term has ended', () => {
    const expiresAt = '2026-05-01T04:00:00Z'
    expect(cardState({ status: 'inactive', expires_at: expiresAt }, now)).toEqual({ kind: 'lapsed', expiresAt })
  })
})

describe('remedyFor', () => {
  const past = '2026-10-01T00:00:00Z'

  it('is nothing for an active card', () => {
    expect(remedyFor({ status: 'active', expires_at: null }, now)).toBeNull()
  })

  it('is renew for an expired membership', () => {
    expect(remedyFor({ status: 'active', expires_at: past }, now)).toBe('renew')
  })

  it('is contact for a deactivated membership, expired or not', () => {
    expect(remedyFor({ status: 'inactive', expires_at: null }, now)).toBe('contact')
    expect(remedyFor({ status: 'inactive', expires_at: past }, now)).toBe('contact')
  })
})
