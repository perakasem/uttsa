import { describe, expect, it } from 'vitest'

import { linkGoogleIdentity, newMember, service, signIn, uniqueEmail } from './support'

async function memberRow(id: string) {
  const { data, error } = await service.from('members').select('*').eq('id', id).single()
  if (error) throw error
  return data
}

async function addToRoster(email: string) {
  const { data, error } = await service
    .from('members')
    .insert({ full_name: 'Roster Name', email })
    .select('id')
    .single()
  if (error) throw error
  return data.id
}

describe('binding a roster row to an auth account', () => {
  it('invite first: binds when the invited account confirms its email', async () => {
    const email = uniqueEmail('invitee')
    const { data } = await service.auth.admin.createUser({ email, email_confirm: false })
    const id = await addToRoster(email)
    expect((await memberRow(id)).auth_user_id).toBeNull()

    await service.auth.admin.updateUserById(data.user!.id, { email_confirm: true })
    expect((await memberRow(id)).auth_user_id).toBe(data.user!.id)
  })

  it('account first: binds at insert when a confirmed account already has the address', async () => {
    const email = uniqueEmail('existing')
    const { data } = await service.auth.admin.createUser({ email, email_confirm: true })
    const id = await addToRoster(email)
    expect((await memberRow(id)).auth_user_id).toBe(data.user!.id)
  })

  it('an unconfirmed account never binds', async () => {
    const email = uniqueEmail('unconfirmed')
    await service.auth.admin.createUser({ email, email_confirm: false })
    const id = await addToRoster(email)
    expect((await memberRow(id)).auth_user_id).toBeNull()
  })

  it('a bound invited member can read their own row before setup', async () => {
    const email = uniqueEmail('reader')
    await service.auth.admin.createUser({ email, email_confirm: true })
    const id = await addToRoster(email)
    const client = await signIn(email)
    const { data } = await client.from('members').select('id, status').eq('id', id)
    expect(data).toEqual([{ id, status: 'invited' }])
  })
})

describe('save_setup_details', () => {
  it('saves a trimmed name on the caller’s own invited row', async () => {
    const member = await newMember({ signedIn: true, status: 'invited' })
    const { error } = await member.client!.rpc('save_setup_details', { p_full_name: '  New Name  ' })
    expect(error).toBeNull()
    expect((await memberRow(member.id)).full_name).toBe('New Name')
  })

  it.each(['', '   ', 'x'.repeat(201)])('refuses the name %j', async (name) => {
    const member = await newMember({ signedIn: true, status: 'invited' })
    const { error } = await member.client!.rpc('save_setup_details', { p_full_name: name })
    expect(error?.code).toBe('PT422')
  })

  it.each(['active', 'inactive'] as const)('refuses an %s member', async (status) => {
    const member = await newMember({ signedIn: true, status })
    const { error } = await member.client!.rpc('save_setup_details', { p_full_name: 'Changed' })
    expect(error?.code).toBe('PT404')
    expect((await memberRow(member.id)).full_name).toBe(member.name)
  })

  it('touches only the caller’s row', async () => {
    const [me, them] = await Promise.all([
      newMember({ signedIn: true, status: 'invited' }),
      newMember({ signedIn: true, status: 'invited' }),
    ])
    await me.client!.rpc('save_setup_details', { p_full_name: 'Mine' })
    expect((await memberRow(them.id)).full_name).toBe(them.name)
  })
})

describe('complete_setup', () => {
  it('refuses until Google is connected, and the member stays invited', async () => {
    const member = await newMember({ signedIn: true, status: 'invited' })
    const { error } = await member.client!.rpc('complete_setup')
    expect(error?.code).toBe('PT403')
    expect((await memberRow(member.id)).status).toBe('invited')
  })

  it('activates an invited member once Google is connected', async () => {
    const member = await newMember({ signedIn: true, status: 'invited' })
    linkGoogleIdentity(member.authUserId!)
    const { error } = await member.client!.rpc('complete_setup')
    expect(error).toBeNull()
    expect((await memberRow(member.id)).status).toBe('active')
  })

  it('cannot reactivate a deactivated member, Google or not', async () => {
    const member = await newMember({ signedIn: true, status: 'inactive' })
    linkGoogleIdentity(member.authUserId!)
    const { error } = await member.client!.rpc('complete_setup')
    expect(error?.code).toBe('PT404')
    expect((await memberRow(member.id)).status).toBe('inactive')
  })

  it('refuses a signed-in account with no roster row', async () => {
    const email = uniqueEmail('stranger')
    const { data } = await service.auth.admin.createUser({ email, email_confirm: true })
    linkGoogleIdentity(data.user!.id)
    const client = await signIn(email)
    const { error } = await client.rpc('complete_setup')
    expect(error?.code).toBe('PT404')
  })
})
