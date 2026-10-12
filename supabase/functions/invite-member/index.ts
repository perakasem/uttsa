// invite-member: add someone to the roster and email their setup link (PRD A1), or approve
// a membership request (A6), which does the same with the request's details.
//
// The one piece of server code outside Postgres, and only because sending an invite needs
// the service role key (CLAUDE.md hard rule 1: that key exists only here). Everything it
// trusts is decided by the database: the caller's admin status by `is_admin()` under the
// caller's own JWT, the member's secret by the members trigger, the binding to an auth
// account by the confirmation triggers (20261008180000_member_setup.sql).
//
// POST { full_name, email, expires_at? }  ->  201 { member }
// POST { request_id, expires_at? }         ->  201 { member }
//   400 bad input · 403 not an admin · 409 already on the roster, or the request is not
//   pending · 502 email not sent
//
// An approval claims the request first (pending → approved, only if still pending), so two
// admins approving at once cannot both send. Any later failure puts it back to pending.
// Without an expires_at of its own, an approved member is valid to the end of the academic
// year, 1 May (academic_year_end, 20261012200000_approval_term.sql). A renewal request (an
// ended member asking again, 20261012240000_renewal_requests.sql) renews that member in
// place instead: new term, active, their new details, no email. 200 { member, renewed }.

import { createClient } from 'npm:@supabase/supabase-js@2'

const SUPABASE_URL = Deno.env.get('SUPABASE_URL')!
const ANON_KEY = Deno.env.get('SUPABASE_ANON_KEY')!
const SERVICE_ROLE_KEY = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, x-client-info, apikey, content-type',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const MEMBER_FIELDS = 'id, member_code, full_name, email, status, expires_at, auth_user_id, created_at'

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...CORS, 'Content-Type': 'application/json' },
  })
}

type Input =
  | { kind: 'member'; full_name: string; email: string; expires_at: string | null }
  | { kind: 'request'; request_id: string; expires_at: string | null }

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function parse(body: unknown): Input | string {
  if (typeof body !== 'object' || body === null) return 'expected a JSON object'
  const { full_name, email, expires_at, request_id } = body as Record<string, unknown>
  if (expires_at != null && (typeof expires_at !== 'string' || Number.isNaN(Date.parse(expires_at)))) {
    return 'expires_at must be an ISO timestamp or null'
  }
  const expires = (expires_at as string | null | undefined) ?? null
  if (request_id !== undefined) {
    if (typeof request_id !== 'string' || !UUID.test(request_id)) return 'request_id must be a uuid'
    return { kind: 'request', request_id, expires_at: expires }
  }
  if (typeof full_name !== 'string' || !full_name.trim() || full_name.trim().length > 200) {
    return 'full_name is required'
  }
  if (typeof email !== 'string' || !EMAIL.test(email.trim())) return 'a valid email is required'
  return { kind: 'member', full_name: full_name.trim(), email: email.trim().toLowerCase(), expires_at: expires }
}

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response('ok', { headers: CORS })
  if (req.method !== 'POST') return json(405, { error: 'method not allowed' })

  // Authorise as the caller, not as the service role: is_admin() reads auth.uid() from
  // their JWT, so a member's token gets `false` and nothing below runs.
  const caller = createClient(SUPABASE_URL, ANON_KEY, {
    global: { headers: { Authorization: req.headers.get('Authorization') ?? '' } },
    auth: { persistSession: false, autoRefreshToken: false },
  })
  const { data: isAdmin, error: adminError } = await caller.rpc('is_admin')
  if (adminError || isAdmin !== true) return json(403, { error: 'admins only' })

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return json(400, { error: 'expected a JSON object' })
  }
  const input = parse(body)
  if (typeof input === 'string') return json(400, { error: input })

  const service = createClient(SUPABASE_URL, SERVICE_ROLE_KEY, {
    auth: { persistSession: false, autoRefreshToken: false },
  })

  // What goes on the roster: the admin's input, or the claimed request's details.
  let row: Record<string, unknown>
  let requestId: string | null = null
  if (input.kind === 'member') {
    row = { full_name: input.full_name, email: input.email, expires_at: input.expires_at }
  } else {
    const { data: who } = await caller.auth.getUser()
    const { data: request, error } = await service
      .from('membership_requests')
      .update({ status: 'approved', decided_at: new Date().toISOString(), decided_by: who.user?.id ?? null })
      .eq('id', input.request_id)
      .eq('status', 'pending')
      .select('id, email, full_name, level, institution, institution_other, major, renewal, member_id')
      .maybeSingle()
    if (error) return json(500, { error: 'could not approve the request' })
    if (!request) return json(409, { error: 'the request is not pending' })
    requestId = request.id

    let expires = input.expires_at
    if (expires === null) {
      const { data: yearEnd, error: termError } = await service.rpc('academic_year_end')
      if (termError || typeof yearEnd !== 'string') {
        await service
          .from('membership_requests')
          .update({ status: 'pending', decided_at: null, decided_by: null })
          .eq('id', requestId)
        return json(500, { error: 'could not work out the membership term' })
      }
      expires = yearEnd
    }

    // A renewal: the member already has an account. A new term, active again, and the
    // details they gave now; no new member and no email.
    if (request.renewal) {
      const { data: renewed, error: renewError } = await service
        .from('members')
        .update({
          status: 'active',
          expires_at: expires,
          // The card welcomes them back once for this (src/lib/welcome.ts).
          renewed_at: new Date().toISOString(),
          level: request.level,
          institution: request.institution,
          institution_other: request.institution_other,
          major: request.major,
        })
        .eq('id', request.member_id)
        .select(MEMBER_FIELDS)
        .maybeSingle()
      if (renewError || !renewed) {
        await service
          .from('membership_requests')
          .update({ status: 'pending', decided_at: null, decided_by: null })
          .eq('id', requestId)
        return json(renewError ? 500 : 409, { error: renewError ? 'could not renew' : 'no longer on the roster' })
      }
      return json(200, { member: renewed, renewed: true })
    }

    row = {
      full_name: request.full_name,
      email: request.email,
      level: request.level,
      institution: request.institution,
      institution_other: request.institution_other,
      major: request.major,
      expires_at: expires,
    }
  }

  // Anything that stops the approval puts the request back, so it can be tried again.
  async function reopen() {
    if (requestId) {
      await service
        .from('membership_requests')
        .update({ status: 'pending', decided_at: null, decided_by: null })
        .eq('id', requestId)
    }
  }

  // member_code is random; a collision is a unique violation on the code, retried. One on
  // the email means they are already on the roster.
  let member: Record<string, unknown> | null = null
  for (let attempt = 0; attempt < 3 && !member; attempt++) {
    const { data, error } = await service.from('members').insert(row).select(MEMBER_FIELDS).single()
    if (!error) member = data
    else if (error.code === '23505' && error.message.includes('email')) {
      await reopen()
      return json(409, { error: 'already on the roster' })
    } else if (error.code !== '23505') {
      await reopen()
      return json(500, { error: 'could not add member' })
    }
  }
  if (!member) {
    await reopen()
    return json(500, { error: 'could not add member' })
  }
  const email = row.email as string

  // Land on /setup when we know the app's origin; GoTrue checks it against the redirect
  // allow-list and falls back to site_url, where the route guard sends an invited member
  // to /setup anyway.
  const origin = req.headers.get('Origin')
  const redirectTo = origin && /^https?:\/\//.test(origin) ? `${origin}/setup` : undefined

  const invite = await service.auth.admin.inviteUserByEmail(email, { redirectTo })
  let sent = !invite.error

  // The address already has a confirmed account (they signed in before being added). An
  // invite cannot be sent to it, but a sign-in link can, and the members trigger has
  // already bound the row, so the link lands them in setup all the same.
  if (invite.error?.code === 'email_exists') {
    const anon = createClient(SUPABASE_URL, ANON_KEY, {
      auth: { persistSession: false, autoRefreshToken: false },
    })
    const otp = await anon.auth.signInWithOtp({
      email,
      options: { shouldCreateUser: false, emailRedirectTo: redirectTo },
    })
    sent = !otp.error
  }

  // No email, no member: an invited row nobody was told about is a roster entry that can
  // never finish setup. Remove it so the admin can simply try again.
  if (!sent) {
    await service.from('members').delete().eq('id', member.id)
    await reopen()
    return json(502, { error: 'the setup email could not be sent' })
  }

  if (requestId) {
    await service.from('membership_requests').update({ member_id: member.id }).eq('id', requestId)
  }

  return json(201, { member })
})
