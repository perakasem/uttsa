import { describe, expect, it } from 'vitest'

import { anon, newAdmin, newMember, newPartner, service } from './support'

const TABLES = ['members', 'member_secrets', 'partners', 'rewards', 'reward_tiers', 'redemptions', 'admins'] as const

describe('anonymous client', () => {
  it.each(TABLES)('cannot select from %s', async (table) => {
    const { data, error } = await anon.from(table).select('*').limit(1)
    // Permission denied, not an empty list: there is no grant to fall back on.
    expect(data).toBeNull()
    expect(error?.code).toBe('42501')
  })

  it.each(TABLES)('cannot insert into %s', async (table) => {
    const { error } = await anon.from(table).insert({} as never)
    expect(error?.code).toBe('42501')
  })
})

describe('member isolation', () => {
  it("cannot select another member's row", async () => {
    const [me, them] = await Promise.all([newMember({ signedIn: true }), newMember()])
    const { data: theirs } = await me.client!.from('members').select('id').eq('id', them.id)
    const { data: all } = await me.client!.from('members').select('id')

    expect(theirs).toEqual([])
    expect(all).toEqual([{ id: me.id }])
  })

  it("cannot select another member's secret, and reads exactly their own", async () => {
    const [me, them] = await Promise.all([newMember({ signedIn: true }), newMember()])
    const { data: theirs } = await me.client!.from('member_secrets').select('*').eq('member_id', them.id)
    const { data: mine } = await me.client!.from('member_secrets').select('member_id, secret')

    expect(theirs).toEqual([])
    expect(mine).toHaveLength(1)
    expect(mine![0]!.member_id).toBe(me.id)
  })

  it("cannot select another member's redemptions", async () => {
    const partner = await newPartner()
    const [me, them] = await Promise.all([newMember({ signedIn: true }), newMember({ signedIn: true })])
    await them.client!.rpc('self_report', { p_partner_id: partner.id })
    await me.client!.rpc('self_report', { p_partner_id: partner.id })

    const { data } = await me.client!.from('redemptions').select('member_id')
    expect(data).toEqual([{ member_id: me.id }])
  })

  it('cannot see the admins table', async () => {
    const me = await newMember({ signedIn: true })
    const { data } = await me.client!.from('admins').select('*')
    expect(data).toEqual([])
  })
})

describe('no client writes redemptions (hard rule 2)', () => {
  it('a member cannot insert, update or delete', async () => {
    const partner = await newPartner()
    const me = await newMember({ signedIn: true })
    const { data: id } = await me.client!.rpc('self_report', { p_partner_id: partner.id })

    const insert = await me.client!.from('redemptions').insert({
      member_id: me.id,
      partner_id: partner.id,
      method: 'scan',
      result: 'valid',
    })
    const update = await me.client!.from('redemptions').update({ bill_amount: 1 }).eq('id', id!)
    const del = await me.client!.from('redemptions').delete().eq('id', id!)

    expect(insert.error?.code).toBe('42501')
    expect(update.error?.code).toBe('42501')
    expect(del.error?.code).toBe('42501')
  })

  it('an admin cannot either', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const insert = await admin.from('redemptions').insert({
      partner_id: partner.id,
      method: 'scan',
      result: 'valid',
    })
    expect(insert.error?.code).toBe('42501')
  })
})

describe('members cannot change their own standing', () => {
  it('an inactive member cannot set themselves active', async () => {
    const me = await newMember({ signedIn: true, status: 'inactive' })
    await me.client!.from('members').update({ status: 'active' }).eq('id', me.id)
    const { data } = await service.from('members').select('status').eq('id', me.id).single()
    expect(data!.status).toBe('inactive')
  })
})

describe('partners and rewards', () => {
  it('members see active partners, never the link hash', async () => {
    const [active, inactive] = await Promise.all([newPartner(), newPartner()])
    await service.from('partners').update({ active: false }).eq('id', inactive.id)
    const me = await newMember({ signedIn: true })

    const { data } = await me.client!.from('partners').select('id, name').in('id', [active.id, inactive.id])
    expect(data!.map((p) => p.id)).toEqual([active.id])

    const hash = await me.client!.from('partners').select('link_token_hash')
    expect(hash.error?.code).toBe('42501')
  })

  it("members see an active partner's active reward, not an inactive partner's", async () => {
    const [active, inactive] = await Promise.all([newPartner(), newPartner()])
    await service.from('partners').update({ active: false }).eq('id', inactive.id)
    const me = await newMember({ signedIn: true })

    const { data } = await me.client!.from('rewards').select('id').in('id', [active.rewardId, inactive.rewardId])
    expect(data!.map((r) => r.id)).toEqual([active.rewardId])
  })

  it('a partner has at most one active reward', async () => {
    const partner = await newPartner()
    const { error } = await service.from('rewards').insert({ partner_id: partner.id, title: 'second' })
    expect(error?.code).toBe('23505')
  })

  it('admins see inactive partners but still not the link hash', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    await service.from('partners').update({ active: false }).eq('id', partner.id)

    const { data } = await admin.from('partners').select('id').eq('id', partner.id)
    expect(data).toEqual([{ id: partner.id }])
    const hash = await admin.from('partners').select('link_token_hash')
    expect(hash.error?.code).toBe('42501')
  })
})

describe('admins', () => {
  it('see every member and every redemption', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await member.client!.rpc('self_report', { p_partner_id: partner.id })

    const { data: members } = await admin.from('members').select('id').eq('id', member.id)
    const { data: rows } = await admin.from('redemptions').select('id').eq('member_id', member.id)
    expect(members).toHaveLength(1)
    expect(rows).toHaveLength(1)
  })

  it('cannot read member secrets from the client', async () => {
    const admin = await newAdmin()
    const member = await newMember()
    const { data } = await admin.from('member_secrets').select('*').eq('member_id', member.id)
    expect(data).toEqual([])
  })

  it('can deactivate a member (A4)', async () => {
    const admin = await newAdmin()
    const member = await newMember()
    const { error } = await admin.from('members').update({ status: 'inactive' }).eq('id', member.id)
    expect(error).toBeNull()
    const { data } = await service.from('members').select('status').eq('id', member.id).single()
    expect(data!.status).toBe('inactive')
  })

  it('can rename a member and renew their membership', async () => {
    const admin = await newAdmin()
    const member = await newMember({ expiresAt: '2025-04-30T03:59:59+00:00' })
    const renewed = '2027-04-30T03:59:59+00:00'
    const { error } = await admin
      .from('members')
      .update({ full_name: 'Renamed Member', expires_at: renewed })
      .eq('id', member.id)
    expect(error).toBeNull()
    const { data } = await service.from('members').select('full_name, expires_at').eq('id', member.id).single()
    expect(data!.full_name).toBe('Renamed Member')
    expect(Date.parse(data!.expires_at!)).toBe(Date.parse(renewed))
  })

  it('cannot insert members directly: that path skips the invite (A1)', async () => {
    const admin = await newAdmin()
    const { error } = await admin.from('members').insert({ full_name: 'x', email: 'x@test.invalid' })
    expect(error?.code).toBe('42501')
  })
})

describe('every member gets a secret', () => {
  it('the trigger creates a 32-byte secret on insert', async () => {
    const member = await newMember()
    expect(member.secret).toHaveLength(32)
  })

  it('a generated member code has the expected shape', async () => {
    const { data, error } = await service
      .from('members')
      .insert({ full_name: 'Generated Code', email: `gen-${crypto.randomUUID()}@test.invalid` })
      .select('member_code')
      .single()
    expect(error).toBeNull()
    expect(data!.member_code).toMatch(/^M-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{5}$/)
  })
})
