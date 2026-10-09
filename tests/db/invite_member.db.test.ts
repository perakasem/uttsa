import { describe, expect, it } from 'vitest'

import {
  anonKeyForTests,
  emailBody,
  emailsTo,
  functionsUrl,
  newAdmin,
  newMember,
  service,
  uniqueEmail,
} from './support'

/* supabase/functions/invite-member. Needs the edge runtime (`supabase start`, not
 * `--exclude edge-runtime`). */

async function invite(token: string | null, body: unknown, origin = 'http://127.0.0.1:3000') {
  const res = await fetch(`${functionsUrl}/invite-member`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      apikey: anonKeyForTests,
      Origin: origin,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  })
  return { status: res.status, body: (await res.json().catch(() => null)) as Record<string, any> | null }
}

async function adminToken() {
  const admin = await newAdmin()
  const { data } = await admin.auth.getSession()
  return data.session!.access_token
}

async function rosterRow(email: string) {
  const { data } = await service.from('members').select('*').eq('email', email)
  return data ?? []
}

describe('invite-member', () => {
  it('an admin adds a member: an invited row, and the setup email arrives', async () => {
    const token = await adminToken()
    const email = uniqueEmail('new-member')
    const { status, body } = await invite(token, { full_name: 'Invited Person', email })

    expect(status).toBe(201)
    expect(body!.member).toMatchObject({ full_name: 'Invited Person', email, status: 'invited' })
    expect(body!.member.member_code).toMatch(/^M-[0-9A-Z]{5}$/)
    expect(await rosterRow(email)).toHaveLength(1)

    const mail = await emailsTo(email)
    expect(mail).toHaveLength(1)
    const html = await emailBody(mail[0]!.ID)
    // The link goes through GoTrue's verify endpoint and on to /setup.
    expect(html).toMatch(/type=invite/)
    expect(html).toMatch(/redirect_to=http(%3A|:)\/\/127\.0\.0\.1(%3A|:)3000\/setup/)
  })

  it('lowercases and trims the email, and stores an optional end date', async () => {
    const token = await adminToken()
    const email = uniqueEmail('cased')
    const expires = '2027-05-01T04:00:00.000Z'
    const { status, body } = await invite(token, {
      full_name: '  Spaced Name ',
      email: `  ${email.toUpperCase()} `,
      expires_at: expires,
    })
    expect(status).toBe(201)
    expect(body!.member).toMatchObject({ full_name: 'Spaced Name', email })
    expect(new Date(body!.member.expires_at).toISOString()).toBe(expires)
  })

  it('refuses a member', async () => {
    const member = await newMember({ signedIn: true })
    const { data } = await member.client!.auth.getSession()
    const email = uniqueEmail('by-member')
    const { status } = await invite(data.session!.access_token, { full_name: 'X', email })
    expect(status).toBe(403)
    expect(await rosterRow(email)).toHaveLength(0)
    expect(await emailsTo(email, { timeoutMs: 1000 })).toHaveLength(0)
  })

  it('refuses a caller with no session', async () => {
    const { status } = await invite(null, { full_name: 'X', email: uniqueEmail() })
    expect([401, 403]).toContain(status)
  })

  it('refuses someone already on the roster, and sends nothing', async () => {
    const token = await adminToken()
    const email = uniqueEmail('twice')
    await invite(token, { full_name: 'Once', email })
    const { status } = await invite(token, { full_name: 'Twice', email })
    expect(status).toBe(409)
    expect(await rosterRow(email)).toHaveLength(1)
    expect(await emailsTo(email, { timeoutMs: 1500 })).toHaveLength(1)
  })

  it.each([
    ['no name', { email: 'a@b.co' }],
    ['blank name', { full_name: '  ', email: 'a@b.co' }],
    ['bad email', { full_name: 'X', email: 'not-an-email' }],
    ['bad date', { full_name: 'X', email: 'a@b.co', expires_at: 'soon' }],
  ])('rejects %s', async (_label, body) => {
    const token = await adminToken()
    const { status } = await invite(token, body)
    expect(status).toBe(400)
  })

  it('an address with an existing account gets a sign-in link and is bound at once', async () => {
    const token = await adminToken()
    const email = uniqueEmail('signed-in-before')
    const { data } = await service.auth.admin.createUser({ email, email_confirm: true })
    const { status } = await invite(token, { full_name: 'Came Early', email })

    expect(status).toBe(201)
    const [row] = await rosterRow(email)
    expect(row!.auth_user_id).toBe(data.user!.id)
    expect(row!.status).toBe('invited')
    expect(await emailsTo(email)).toHaveLength(1)
  })
})
