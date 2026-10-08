import { describe, expect, it } from 'vitest'

import { anon, newMember, newPartner, redemptionsAtPartner, redemptionsFor } from './support'

async function lookup(code: string, token: string) {
  return anon.rpc('lookup_member', { p_member_code: code, p_partner_token: token })
}

describe('lookup_member', () => {
  it('logs method = manual for a valid member, with name and reward', async () => {
    const partner = await newPartner()
    const member = await newMember()
    const { data, error } = await lookup(member.code, partner.token)

    expect(error).toBeNull()
    expect(data).toEqual({
      result: 'valid',
      member_name: member.name,
      reward_title: partner.rewardTitle,
      repeat: false,
    })
    const rows = await redemptionsFor(member.id)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ method: 'manual', result: 'valid', partner_id: partner.id })
  })

  it('accepts the code as staff type it: lowercase, padded', async () => {
    const partner = await newPartner()
    const member = await newMember()
    const { data } = await lookup(`  ${member.code.toLowerCase()} `, partner.token)
    expect(data?.result).toBe('valid')
  })

  it.each([
    ['inactive', { status: 'inactive' as const }],
    ['expired', { expiresAt: new Date(Date.now() - 60_000).toISOString() }],
  ])('an %s member returns inactive_member, logged manual', async (_label, options) => {
    const partner = await newPartner()
    const member = await newMember(options)
    const { data } = await lookup(member.code, partner.token)

    expect(data).toEqual({ result: 'inactive_member', member_name: null, reward_title: null, repeat: false })
    expect((await redemptionsFor(member.id))[0]).toMatchObject({ method: 'manual', result: 'inactive_member' })
  })

  it('an unknown code returns unrecognised, logged with no member', async () => {
    const partner = await newPartner()
    const { data } = await lookup('M-ZZZZZ', partner.token)
    expect(data?.result).toBe('unrecognised')
    const rows = await redemptionsAtPartner(partner.id)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ member_id: null, method: 'manual', result: 'unrecognised' })
  })

  it('a repeat within 60 seconds is flagged and still logged', async () => {
    const partner = await newPartner()
    const member = await newMember()
    await lookup(member.code, partner.token)
    const { data } = await lookup(member.code, partner.token)
    expect(data).toMatchObject({ result: 'valid', repeat: true })
    expect(await redemptionsFor(member.id)).toHaveLength(2)
  })

  it('is refused past 10 calls a minute, and the refusal logs nothing', async () => {
    const partner = await newPartner()
    const member = await newMember()
    for (let i = 0; i < 10; i++) {
      const { error } = await lookup(member.code, partner.token)
      expect(error, `call ${i + 1}`).toBeNull()
    }
    const eleventh = await lookup(member.code, partner.token)

    expect(eleventh.data).toBeNull()
    expect(eleventh.error?.code).toBe('PT429')
    expect(await redemptionsAtPartner(partner.id)).toHaveLength(10)
  })

  it('counts enumeration attempts against the limit', async () => {
    const partner = await newPartner()
    for (let i = 0; i < 10; i++) await lookup(`M-ZZZZ${'23456789AB'[i]}`, partner.token)
    const { error } = await lookup('M-ZZZZC', partner.token)
    expect(error?.code).toBe('PT429')
  })

  it('limits each partner separately', async () => {
    const [busy, quiet] = await Promise.all([newPartner(), newPartner()])
    const member = await newMember()
    for (let i = 0; i < 10; i++) await lookup(member.code, busy.token)
    const { error } = await lookup(member.code, quiet.token)
    expect(error).toBeNull()
  })

  it('eleven simultaneous calls still log at most ten', async () => {
    const partner = await newPartner()
    const member = await newMember()
    const results = await Promise.all(Array.from({ length: 11 }, () => lookup(member.code, partner.token)))
    expect(results.filter((r) => r.error?.code === 'PT429')).toHaveLength(1)
    expect(await redemptionsAtPartner(partner.id)).toHaveLength(10)
  })

  it('a bad partner token raises an error and logs nothing', async () => {
    const member = await newMember()
    const { data, error } = await lookup(member.code, 'not-a-real-token')
    expect(data).toBeNull()
    expect(error?.code).toBe('PT401')
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })
})
