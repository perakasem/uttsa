import { afterAll, describe, expect, it } from 'vitest'

import type { Database } from '../../src/lib/database.types'
import {
  anon,
  anonKeyForTests,
  emailBody,
  emailsTo,
  functionsUrl,
  newAdmin,
  newMember,
  service,
  sql,
  uniqueEmail,
} from './support'

/* Membership requests (gate 7; PRD M7, A6): request_membership, decline_membership_request,
 * and approval through invite-member. Approval needs the edge runtime (`supabase start`).
 *
 * request_membership's rate limit counts every request in the last 10 minutes, so this
 * file removes its own requests when it finishes, and the limit test counts what is
 * already there instead of assuming an empty window. */

type RequestArgs = Database['public']['Functions']['request_membership']['Args']

function request(overrides: Partial<RequestArgs> = {}): RequestArgs {
  return {
    p_email: uniqueEmail('applicant'),
    p_full_name: 'Applicant Name',
    p_level: 'undergrad',
    p_institution: 'utsc',
    p_institution_other: '',
    p_major: 'Biology',
    ...overrides,
  }
}

async function requestsFor(email: string) {
  const { data, error } = await service.from('membership_requests').select('*').eq('email', email)
  if (error) throw error
  return data
}

async function pendingRequest(overrides: Partial<RequestArgs> = {}) {
  const args = request(overrides)
  const { error } = await anon.rpc('request_membership', args)
  if (error) throw error
  const [row] = await requestsFor(args.p_email.trim().toLowerCase())
  return row!
}

async function approve(token: string | null, body: unknown) {
  const res = await fetch(`${functionsUrl}/invite-member`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      apikey: anonKeyForTests,
      Origin: 'http://127.0.0.1:3000',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  })
  return { status: res.status, body: (await res.json().catch(() => null)) as Record<string, any> | null }
}

async function tokenOf(client: Awaited<ReturnType<typeof newAdmin>>) {
  const { data } = await client.auth.getSession()
  return data.session!.access_token
}

afterAll(async () => {
  await service.from('membership_requests').delete().like('email', '%@test.invalid')
})

describe('request_membership', () => {
  it('stores a pending request with a trimmed, lowercased email, and no member or account', async () => {
    const email = uniqueEmail('Cased')
    const { data, error } = await anon.rpc(
      'request_membership',
      request({ p_email: `  ${email.toUpperCase()} `, p_full_name: '  Asked Name ', p_major: ' Physics ' }),
    )
    expect(error).toBeNull()
    expect(data).toBe('requested')

    const rows = await requestsFor(email.toLowerCase())
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      full_name: 'Asked Name',
      major: 'Physics',
      level: 'undergrad',
      institution: 'utsc',
      institution_other: null,
      status: 'pending',
      member_id: null,
    })
    const { data: members } = await service.from('members').select('id').eq('email', email.toLowerCase())
    expect(members).toEqual([])
    expect(sql(`select count(*) from auth.users where email = :'email';`, { email: email.toLowerCase() })).toBe('0')
  })

  it('answers member, and stores nothing, for a current member', async () => {
    const member = await newMember({ status: 'active' })
    const { data, error } = await anon.rpc('request_membership', request({ p_email: member.email }))
    expect(error).toBeNull()
    expect(data).toBe('member')
    expect(await requestsFor(member.email)).toEqual([])
  })

  it('answers invited, and stores nothing, for a member who has not finished setup', async () => {
    const member = await newMember({ status: 'invited' })
    const { data } = await anon.rpc('request_membership', request({ p_email: member.email }))
    expect(data).toBe('invited')
    expect(await requestsFor(member.email)).toEqual([])
  })

  it('answers pending, and stores nothing new, for an address already pending', async () => {
    const first = await pendingRequest()
    const { data, error } = await anon.rpc('request_membership', request({ p_email: first.email, p_full_name: 'Again' }))
    expect(error).toBeNull()
    expect(data).toBe('pending')
    const rows = await requestsFor(first.email)
    expect(rows).toHaveLength(1)
    expect(rows[0]!.full_name).toBe('Applicant Name')
  })

  it('takes a new request from an address that was declined', async () => {
    const admin = await newAdmin()
    const first = await pendingRequest()
    await admin.rpc('decline_membership_request', { p_request_id: first.id })
    const { data, error } = await anon.rpc('request_membership', request({ p_email: first.email }))
    expect(error).toBeNull()
    expect(data).toBe('requested')
    expect((await requestsFor(first.email)).map((r) => r.status).sort()).toEqual(['declined', 'pending'])
  })

  it.each([
    ['a bad email', { p_email: 'not-an-email' }],
    ['a blank name', { p_full_name: '   ' }],
    ['a blank major', { p_major: '' }],
    ['other without a name', { p_institution: 'other' as const, p_institution_other: ' ' }],
    ['a name without other', { p_institution_other: 'Waterloo' }],
  ])('rejects %s', async (_label, overrides) => {
    const args = request(overrides)
    const { error } = await anon.rpc('request_membership', args)
    expect(error?.code).toBe('PT422')
    expect(await requestsFor(args.p_email)).toEqual([])
  })

  it('accepts other with a name', async () => {
    const row = await pendingRequest({ p_institution: 'other', p_institution_other: ' Waterloo ' })
    expect(row).toMatchObject({ institution: 'other', institution_other: 'Waterloo' })
  })
})

describe('renewal requests', () => {
  const ended = {
    expired: { status: 'active' as const, expiresAt: new Date(Date.now() - 86_400_000).toISOString() },
  }

  it('stores a renewal of an expired membership, naming the member', async () => {
    const member = await newMember(ended.expired)
    const { data } = await anon.rpc('request_membership', request({ p_email: member.email }))
    expect(data).toBe('renewal')
    expect(await requestsFor(member.email)).toMatchObject([{ status: 'pending', renewal: true, member_id: member.id }])
  })

  it('answers deactivated, and stores nothing, for a member an admin deactivated, expired or not', async () => {
    for (const expiresAt of [null, ended.expired.expiresAt]) {
      const member = await newMember({ status: 'inactive', expiresAt })
      const { data } = await anon.rpc('request_membership', request({ p_email: member.email }))
      expect(data).toBe('deactivated')
      expect(await requestsFor(member.email)).toEqual([])
    }
  })

  it('answers pending to a second renewal while one waits', async () => {
    const member = await newMember(ended.expired)
    await anon.rpc('request_membership', request({ p_email: member.email }))
    const { data } = await anon.rpc('request_membership', request({ p_email: member.email }))
    expect(data).toBe('pending')
    expect(await requestsFor(member.email)).toHaveLength(1)
  })

  it('approving renews the member in place: a new term, active, their new details, and no email', async () => {
    const admin = await newAdmin()
    const member = await newMember(ended.expired)
    await anon.rpc('request_membership', request({ p_email: member.email, p_level: 'alumni', p_major: 'Law' }))
    const [pending] = await requestsFor(member.email)

    const { status, body } = await approve(await tokenOf(admin), { request_id: pending!.id })
    expect(status).toBe(200)
    expect(body).toMatchObject({ renewed: true, member: { id: member.id, status: 'active' } })

    const { data: row } = await service.from('members').select('*').eq('id', member.id).single()
    const { data: yearEnd } = await service.rpc('academic_year_end')
    expect(row).toMatchObject({ status: 'active', level: 'alumni', major: 'Law' })
    // So the card can welcome them back (src/lib/welcome.ts).
    expect(Date.now() - Date.parse(row!.renewed_at!)).toBeLessThan(60_000)
    expect(Date.parse(row!.expires_at!)).toBe(Date.parse(yearEnd!))
    expect((await service.from('members').select('id').eq('email', member.email)).data).toHaveLength(1)
    expect((await requestsFor(member.email))[0]).toMatchObject({ status: 'approved', member_id: member.id })
    expect(await emailsTo(member.email, { timeoutMs: 1000 })).toEqual([])
  })
})

describe('membership_requests table', () => {
  it('is closed to anonymous callers and members, and readable by admins', async () => {
    const row = await pendingRequest()
    const member = await newMember({ signedIn: true })
    const admin = await newAdmin()

    for (const client of [anon, member.client!]) {
      const read = await client.from('membership_requests').select('id').eq('id', row.id)
      // Anonymous: permission denied. A member: no rows under RLS.
      expect(read.data ?? []).toEqual([])
      const insert = await client
        .from('membership_requests')
        .insert({ email: uniqueEmail('direct'), full_name: 'X', level: 'grad', institution: 'utm', major: 'Y' })
      expect(insert.error).not.toBeNull()
      await client.from('membership_requests').update({ status: 'approved' }).eq('id', row.id)
      await client.from('membership_requests').delete().eq('id', row.id)
    }
    expect((await requestsFor(row.email))[0]!.status).toBe('pending')

    const { data } = await admin.from('membership_requests').select('id').eq('id', row.id)
    expect(data).toEqual([{ id: row.id }])
  })
})

describe('approving through invite-member', () => {
  it('creates an invited member with the details, sends the invite, and marks the request', async () => {
    const admin = await newAdmin()
    const row = await pendingRequest({ p_level: 'alumni', p_institution: 'tmu', p_major: 'Nursing' })

    const { status, body } = await approve(await tokenOf(admin), { request_id: row.id })
    expect(status).toBe(201)
    expect(body!.member).toMatchObject({ email: row.email, full_name: 'Applicant Name', status: 'invited' })

    const { data: member } = await service.from('members').select('*').eq('email', row.email).single()
    expect(member).toMatchObject({ level: 'alumni', institution: 'tmu', major: 'Nursing', status: 'invited' })
    // Valid to the next 1 May, the end of the academic year.
    const { data: yearEnd } = await service.rpc('academic_year_end')
    expect(Date.parse(member!.expires_at!)).toBe(Date.parse(yearEnd!))

    const [after] = await requestsFor(row.email)
    expect(after).toMatchObject({ status: 'approved', member_id: member!.id })
    expect(after!.decided_at).not.toBeNull()
    expect(after!.decided_by).not.toBeNull()

    const mail = await emailsTo(row.email)
    expect(mail).toHaveLength(1)
    expect(await emailBody(mail[0]!.ID)).toMatch(/type=invite/)
  })

  it('creates and sends nothing for a request that is not pending', async () => {
    const admin = await newAdmin()
    const row = await pendingRequest()
    await admin.rpc('decline_membership_request', { p_request_id: row.id })

    const { status } = await approve(await tokenOf(admin), { request_id: row.id })
    expect(status).toBe(409)
    const { data: members } = await service.from('members').select('id').eq('email', row.email)
    expect(members).toEqual([])
    expect(await emailsTo(row.email, { timeoutMs: 1000 })).toEqual([])
  })

  it('reopens the request when the address joined the roster meanwhile', async () => {
    const admin = await newAdmin()
    const row = await pendingRequest()
    await service.from('members').insert({ full_name: 'Added Directly', email: row.email })

    const { status } = await approve(await tokenOf(admin), { request_id: row.id })
    expect(status).toBe(409)
    expect((await requestsFor(row.email))[0]).toMatchObject({ status: 'pending', decided_at: null })
  })

  it('refuses a member', async () => {
    const row = await pendingRequest()
    const member = await newMember({ signedIn: true })
    const { data } = await member.client!.auth.getSession()
    const { status } = await approve(data.session!.access_token, { request_id: row.id })
    expect(status).toBe(403)
    expect((await requestsFor(row.email))[0]!.status).toBe('pending')
  })
})

describe('academic_year_end', () => {
  // The first instant after "valid to 1 May": midnight starting 2 May in Toronto.
  it.each([
    ['in the autumn', '2026-10-12T16:00:00Z', '2027-05-02T04:00:00.000Z'],
    ['in the winter, on standard time', '2027-01-15T17:00:00Z', '2027-05-02T04:00:00.000Z'],
    ['late on 1 May itself', '2027-05-02T03:00:00Z', '2027-05-02T04:00:00.000Z'],
    ['from 2 May, the next year', '2027-05-02T04:30:00Z', '2028-05-02T04:00:00.000Z'],
  ])('%s', async (_label, now, expected) => {
    const { data, error } = await service.rpc('academic_year_end', { p_now: now })
    expect(error).toBeNull()
    expect(new Date(data!).toISOString()).toBe(expected)
  })

  it('is not callable by clients', async () => {
    const member = await newMember({ signedIn: true })
    expect((await anon.rpc('academic_year_end')).error).not.toBeNull()
    expect((await member.client!.rpc('academic_year_end')).error).not.toBeNull()
  })
})

describe('decline_membership_request', () => {
  it('declines a pending request, and sends nothing', async () => {
    const admin = await newAdmin()
    const row = await pendingRequest()
    const { error } = await admin.rpc('decline_membership_request', { p_request_id: row.id })
    expect(error).toBeNull()
    const [after] = await requestsFor(row.email)
    expect(after).toMatchObject({ status: 'declined', member_id: null })
    expect(after!.decided_at).not.toBeNull()
    expect(await emailsTo(row.email, { timeoutMs: 1000 })).toEqual([])
  })

  it('refuses one already decided', async () => {
    const admin = await newAdmin()
    const row = await pendingRequest()
    await admin.rpc('decline_membership_request', { p_request_id: row.id })
    const { error } = await admin.rpc('decline_membership_request', { p_request_id: row.id })
    expect(error?.code).toBe('PT404')
  })

  it('refuses members and anonymous callers', async () => {
    const row = await pendingRequest()
    const member = await newMember({ signedIn: true })
    expect((await member.client!.rpc('decline_membership_request', { p_request_id: row.id })).error?.code).toBe('PT403')
    expect((await anon.rpc('decline_membership_request', { p_request_id: row.id })).error).not.toBeNull()
    expect((await requestsFor(row.email))[0]!.status).toBe('pending')
  })
})

// Last: it fills the window, and afterAll empties it again.
describe('request_membership limit', () => {
  it('is refused past 30 requests in 10 minutes, and the refusal stores nothing', async () => {
    const since = new Date(Date.now() - 10 * 60 * 1000).toISOString()
    const { count } = await service
      .from('membership_requests')
      .select('id', { count: 'exact', head: true })
      .gt('created_at', since)
    for (let i = count ?? 0; i < 30; i++) {
      const { error } = await anon.rpc('request_membership', request())
      expect(error).toBeNull()
    }
    const args = request()
    const { error } = await anon.rpc('request_membership', args)
    expect(error?.code).toBe('PT429')
    expect(await requestsFor(args.p_email)).toEqual([])
  })
})
