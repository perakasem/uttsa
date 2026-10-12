import { describe, expect, it } from 'vitest'

import { randomUUID } from 'node:crypto'

import { anon, newAdmin, newMember, newPartner, service, sql, uniqueEmail } from './support'

async function memberRow(id: string) {
  const { data, error } = await service.from('members').select('id, status, expires_at').eq('id', id).maybeSingle()
  if (error) throw error
  return data
}

async function secretRow(id: string) {
  const { data, error } = await service.from('member_secrets').select('member_id').eq('member_id', id).maybeSingle()
  if (error) throw error
  return data
}

describe('delete_member', () => {
  it("deletes a member with no redemptions, secret included, and returns 'deleted'", async () => {
    const admin = await newAdmin()
    const member = await newMember()

    const { data, error } = await admin.rpc('delete_member', { p_member_id: member.id })

    expect(error).toBeNull()
    expect(data).toBe('deleted')
    expect(await memberRow(member.id)).toBeNull()
    expect(await secretRow(member.id)).toBeNull()
  })

  it("expires a member with redemptions instead, keeps them and their log, and returns 'expired'", async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { error: reportError } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    expect(reportError).toBeNull()
    const before = Date.now()

    const { data, error } = await admin.rpc('delete_member', { p_member_id: member.id })

    expect(error).toBeNull()
    expect(data).toBe('expired')
    const row = await memberRow(member.id)
    expect(row).not.toBeNull()
    expect(row!.status).toBe('active')
    expect(Date.parse(row!.expires_at!)).toBeLessThanOrEqual(Date.now())
    expect(Date.parse(row!.expires_at!)).toBeGreaterThanOrEqual(before - 5000)
    const { count } = await service
      .from('redemptions')
      .select('id', { count: 'exact', head: true })
      .eq('member_id', member.id)
    expect(count).toBe(1)
  })

  it('leaves an already-past expiry where it was', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const lapsed = '2025-04-30T03:59:59+00:00'
    const member = await newMember({ signedIn: true, expiresAt: lapsed })
    // An expired member cannot self-report, so log their past redemption directly.
    const { error: insertError } = await service
      .from('redemptions')
      .insert({ member_id: member.id, partner_id: partner.id, method: 'self_reported', result: 'valid' })
    expect(insertError).toBeNull()

    const { data } = await admin.rpc('delete_member', { p_member_id: member.id })

    expect(data).toBe('expired')
    expect(Date.parse((await memberRow(member.id))!.expires_at!)).toBe(Date.parse(lapsed))
  })

  it('raises PT404 for a member that does not exist', async () => {
    const admin = await newAdmin()
    const { error } = await admin.rpc('delete_member', { p_member_id: '00000000-0000-4000-8000-000000000000' })
    expect(error?.code).toBe('PT404')
  })

  it('deletes their sign-in account too, freeing their Google account for someone new', async () => {
    const admin = await newAdmin()
    const member = await newMember({ signedIn: true })
    const google = `google-${randomUUID()}`
    const identity = (user: string) =>
      sql(
        `insert into auth.identities (provider_id, user_id, identity_data, provider, created_at, updated_at)
         values (:'pid', :'uid', jsonb_build_object('sub', :'pid'), 'google', now(), now());`,
        { pid: google, uid: user },
      )
    identity(member.authUserId!)

    const { data } = await admin.rpc('delete_member', { p_member_id: member.id })
    expect(data).toBe('deleted')
    expect(sql(`select count(*) from auth.users where id = :'id';`, { id: member.authUserId! })).toBe('0')
    expect(sql(`select count(*) from auth.identities where provider_id = :'pid';`, { pid: google })).toBe('0')

    // The same Google account can now be connected to a new member's account.
    const { data: next } = await service.auth.admin.createUser({ email: uniqueEmail('rejoined'), email_confirm: true })
    expect(() => identity(next.user!.id)).not.toThrow()
  })

  it('keeps the account of a member who is also an admin', async () => {
    const admin = await newAdmin()
    const other = await newAdmin()
    const { data: who } = await other.auth.getUser()
    const { data: row } = await service
      .from('members')
      .insert({ full_name: 'Admin Member', email: who.user!.email!, auth_user_id: who.user!.id })
      .select('id')
      .single()

    const { data } = await admin.rpc('delete_member', { p_member_id: row!.id })
    expect(data).toBe('deleted')
    expect(sql(`select count(*) from auth.users where id = :'id';`, { id: who.user!.id })).toBe('1')
    expect(await other.rpc('is_admin')).toMatchObject({ data: true })
  })

  it('keeps the account of a member with redemptions, who is expired instead', async () => {
    const admin = await newAdmin()
    const member = await newMember({ signedIn: true })
    const partner = await newPartner()
    await member.client!.rpc('self_report', { p_partner_id: partner.id })

    const { data } = await admin.rpc('delete_member', { p_member_id: member.id })
    expect(data).toBe('expired')
    expect(sql(`select count(*) from auth.users where id = :'id';`, { id: member.authUserId! })).toBe('1')
  })

  it('raises PT403 for a signed-in member, and deletes nothing', async () => {
    const caller = await newMember({ signedIn: true })
    const target = await newMember()

    const { error } = await caller.client!.rpc('delete_member', { p_member_id: target.id })

    expect(error?.code).toBe('PT403')
    expect(await memberRow(target.id)).not.toBeNull()
  })

  it('is not callable anonymously', async () => {
    const target = await newMember()
    const { error } = await anon.rpc('delete_member', { p_member_id: target.id })
    expect(error).not.toBeNull()
    expect(await memberRow(target.id)).not.toBeNull()
  })
})
