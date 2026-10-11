import { beforeAll, describe, expect, it } from 'vitest'

import {
  anon,
  awayFromBoundary,
  codeFor,
  currentWindow,
  newMember,
  newPartner,
  redemptionsAtPartner,
  redemptionsFor,
  service,
  type TestPartner,
} from './support'

let partner: TestPartner

beforeAll(async () => {
  partner = await newPartner()
})

async function scan(code: string, token = partner.token) {
  return anon.rpc('verify_scan', { p_code: code, p_partner_token: token })
}

describe('verify_scan', () => {
  it('a code for the current window returns valid and inserts one row', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data, error } = await scan(await codeFor(member))

    expect(error).toBeNull()
    expect(data).toEqual({
      result: 'valid',
      member_name: member.name,
      reward_title: partner.rewardTitle,
      repeat: false,
    })
    const rows = await redemptionsFor(member.id)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      partner_id: partner.id,
      reward_id: partner.rewardId,
      method: 'scan',
      result: 'valid',
      bill_amount: null,
    })
  })

  it('returns exactly four fields: never email, secret or member id', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member))
    expect(Object.keys(data!).sort()).toEqual(['member_name', 'repeat', 'result', 'reward_title'])
  })

  it('a code from the previous window returns valid', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member, currentWindow() - 1))
    expect(data?.result).toBe('valid')
  })

  it('a code from the next window returns valid (clock drift)', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member, currentWindow() + 1))
    expect(data?.result).toBe('valid')
  })

  it('a code from four windows ago returns expired_code, logged against the member', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member, currentWindow() - 4))

    expect(data).toEqual({ result: 'expired_code', member_name: null, reward_title: null, repeat: false })
    const rows = await redemptionsFor(member.id)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ result: 'expired_code', method: 'scan' })
  })

  it('a code from yesterday is still recognised as expired, not unrecognised', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member, currentWindow() - 2800))
    expect(data?.result).toBe('expired_code')
  })

  it('a code from two windows ahead is unrecognised', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member, currentWindow() + 2))
    expect(data?.result).toBe('unrecognised')
  })

  it('a code with a wrong signature returns unrecognised, logged with no member', async () => {
    const member = await newMember()
    const before = (await redemptionsAtPartner(partner.id)).length
    const { data } = await scan(`v1.${member.code}.0123456789abcdef`)

    expect(data).toEqual({ result: 'unrecognised', member_name: null, reward_title: null, repeat: false })
    expect(await redemptionsFor(member.id)).toHaveLength(0)
    const after = await redemptionsAtPartner(partner.id)
    expect(after).toHaveLength(before + 1)
    expect(after.at(-1)).toMatchObject({ member_id: null, result: 'unrecognised', method: 'scan' })
  })

  it("another member's signature on this member's code is unrecognised", async () => {
    const [victim, forger] = await Promise.all([newMember(), newMember()])
    await awayFromBoundary()
    const forgedSig = (await codeFor(forger)).split('.')[2]
    const { data } = await scan(`v1.${victim.code}.${forgedSig}`)
    expect(data?.result).toBe('unrecognised')
  })

  it.each([
    ['garbage', 'not a code'],
    ['empty', ''],
    ['wrong version', 'v2.M-A2C4E.0123456789abcdef'],
    ['unknown member', 'v1.M-ZZZZZ.0123456789abcdef'],
    ['uppercase sig', 'v1.M-A2C4E.0123456789ABCDEF'],
  ])('%s returns unrecognised', async (_label, code) => {
    const { data, error } = await scan(code)
    expect(error).toBeNull()
    expect(data?.result).toBe('unrecognised')
  })

  it.each([
    ['inactive', { status: 'inactive' as const }],
    ['expired', { expiresAt: new Date(Date.now() - 60_000).toISOString() }],
    ['still invited', { status: 'invited' as const }],
  ])('an %s member returns inactive_member', async (_label, options) => {
    const member = await newMember(options)
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member))

    expect(data).toEqual({ result: 'inactive_member', member_name: null, reward_title: null, repeat: false })
    const rows = await redemptionsFor(member.id)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ result: 'inactive_member' })
  })

  it('a member whose term ends in the future is valid', async () => {
    const member = await newMember({ expiresAt: new Date(Date.now() + 86_400_000).toISOString() })
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member))
    expect(data?.result).toBe('valid')
  })

  it('a second valid scan within 60 seconds returns repeat = true and inserts nothing', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const code = await codeFor(member)
    const first = await scan(code)
    const second = await scan(code)

    expect(first.data).toMatchObject({ result: 'valid', repeat: false })
    expect(second.data).toEqual({
      result: 'valid',
      member_name: member.name,
      reward_title: partner.rewardTitle,
      repeat: true,
    })
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })

  it('concurrent scans of one card log exactly one row', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const code = await codeFor(member)
    const results = await Promise.all(Array.from({ length: 5 }, () => scan(code)))

    expect(results.map((r) => r.data?.repeat).filter((repeat) => repeat === false)).toHaveLength(1)
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })

  it('the same card at a different partner is not a repeat', async () => {
    const member = await newMember()
    const other = await newPartner()
    await awayFromBoundary()
    const code = await codeFor(member)
    await scan(code)
    const { data } = await scan(code, other.token)
    expect(data?.repeat).toBe(false)
    expect(await redemptionsFor(member.id)).toHaveLength(2)
  })

  it('a bad partner token raises an error and logs nothing', async () => {
    const member = await newMember()
    await awayFromBoundary()
    const { data, error } = await scan(await codeFor(member), 'not-a-real-token')

    expect(data).toBeNull()
    expect(error?.code).toBe('PT401')
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })

  it('an inactive partner is refused like an unknown one', async () => {
    const inactive = await newPartner()
    await service.from('partners').update({ active: false }).eq('id', inactive.id)
    const member = await newMember()
    await awayFromBoundary()
    const { error } = await scan(await codeFor(member), inactive.token)
    expect(error?.code).toBe('PT401')
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })

  it('a partner with no current reward still verifies, with no reward title', async () => {
    const bare = await newPartner()
    await service.from('rewards').update({ active: false }).eq('id', bare.rewardId)
    const member = await newMember()
    await awayFromBoundary()
    const { data } = await scan(await codeFor(member), bare.token)
    expect(data).toEqual({ result: 'valid', member_name: member.name, reward_title: null, repeat: false })
    const [row] = await redemptionsAtPartner(bare.id)
    expect(row!.reward_id).toBeNull()
  })
})
