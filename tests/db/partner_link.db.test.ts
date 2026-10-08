import { describe, expect, it } from 'vitest'

import { anon, awayFromBoundary, codeFor, newAdmin, newMember, newPartner, sha256Hex, service } from './support'

describe('create_partner_link', () => {
  it('returns a token once, stores only its hash, and the token works', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const { data: token, error } = await admin.rpc('create_partner_link', { p_partner_id: partner.id })

    expect(error).toBeNull()
    expect(token).toMatch(/^[A-Za-z0-9_-]{43}$/)
    const { data: row } = await service.from('partners').select('link_token_hash').eq('id', partner.id).single()
    expect(row!.link_token_hash).toBe(sha256Hex(token!))

    const member = await newMember()
    await awayFromBoundary()
    const { data } = await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: token! })
    expect(data?.result).toBe('valid')
  })

  it('generating a new link makes the old one stop working', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const { data: first } = await admin.rpc('create_partner_link', { p_partner_id: partner.id })
    const { data: second } = await admin.rpc('create_partner_link', { p_partner_id: partner.id })
    expect(second).not.toBe(first)

    const member = await newMember()
    await awayFromBoundary()
    const code = await codeFor(member)
    const stale = await anon.rpc('verify_scan', { p_code: code, p_partner_token: first! })
    const fresh = await anon.rpc('verify_scan', { p_code: code, p_partner_token: second! })
    expect(stale.error?.code).toBe('PT401')
    expect(fresh.data?.result).toBe('valid')
  })

  it('refuses a member', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { error } = await member.client!.rpc('create_partner_link', { p_partner_id: partner.id })
    expect(error?.code).toBe('PT403')

    // The original token still works: a refused call changed nothing.
    const scanned = await newMember()
    await awayFromBoundary()
    const { data } = await anon.rpc('verify_scan', { p_code: await codeFor(scanned), p_partner_token: partner.token })
    expect(data?.result).toBe('valid')
  })

  it('is not callable anonymously', async () => {
    const partner = await newPartner()
    const { error } = await anon.rpc('create_partner_link', { p_partner_id: partner.id })
    expect(error).not.toBeNull()
  })

  it('reports an unknown partner', async () => {
    const admin = await newAdmin()
    const { error } = await admin.rpc('create_partner_link', {
      p_partner_id: '00000000-0000-4000-8000-000000000000',
    })
    expect(error?.code).toBe('PT404')
  })
})

describe('link fingerprint (PRD "Logging": which partner link performed the scan)', () => {
  it('every scan and lookup records the link that made it; self-reports record none', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    await anon.rpc('lookup_member', { p_member_code: 'M-ZZZZZ', p_partner_token: partner.token })
    await member.client!.rpc('self_report', { p_partner_id: partner.id })

    const { data: rows } = await service
      .from('redemptions')
      .select('method, link_fingerprint')
      .eq('partner_id', partner.id)
      .order('created_at')
    const fingerprint = sha256Hex(partner.token).slice(0, 12)
    expect(rows).toEqual([
      { method: 'scan', link_fingerprint: fingerprint },
      { method: 'manual', link_fingerprint: fingerprint },
      { method: 'self_reported', link_fingerprint: null },
    ])
  })

  it('old rows keep the old link after regeneration, and admins can match them', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember()
    await awayFromBoundary()
    const code = await codeFor(member)
    await anon.rpc('verify_scan', { p_code: code, p_partner_token: partner.token })
    const { data: fresh } = await admin.rpc('create_partner_link', { p_partner_id: partner.id })
    await anon.rpc('lookup_member', { p_member_code: member.code, p_partner_token: fresh! })

    const { data: current } = await admin.from('partners').select('link_fingerprint').eq('id', partner.id).single()
    const { data: rows } = await admin
      .from('redemptions')
      .select('link_fingerprint')
      .eq('member_id', member.id)
      .order('created_at')

    expect(current!.link_fingerprint).toBe(sha256Hex(fresh!).slice(0, 12))
    expect(rows!.map((r) => r.link_fingerprint)).toEqual([
      sha256Hex(partner.token).slice(0, 12),
      current!.link_fingerprint,
    ])
  })
})
