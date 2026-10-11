// invite-member: add someone to the roster and email their setup link (PRD A1).
//
// The one piece of server code outside Postgres, and only because sending an invite needs
// the service role key (CLAUDE.md hard rule 1: that key exists only here). Everything it
// trusts is decided by the database: the caller's admin status by `is_admin()` under the
// caller's own JWT, the member's secret by the members trigger, the binding to an auth
// account by the confirmation triggers (20261008180000_member_setup.sql).
//
// POST { full_name, email, expires_at? }  ->  201 { member }
//   400 bad input · 403 not an admin · 409 already on the roster · 502 email not sent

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

type Input = { full_name: string; email: string; expires_at: string | null }

function parse(body: unknown): Input | string {
  if (typeof body !== 'object' || body === null) return 'expected a JSON object'
  const { full_name, email, expires_at } = body as Record<string, unknown>
  if (typeof full_name !== 'string' || !full_name.trim() || full_name.trim().length > 200) {
    return 'full_name is required'
  }
  if (typeof email !== 'string' || !EMAIL.test(email.trim())) return 'a valid email is required'
  if (expires_at != null && (typeof expires_at !== 'string' || Number.isNaN(Date.parse(expires_at)))) {
    return 'expires_at must be an ISO timestamp or null'
  }
  return {
    full_name: full_name.trim(),
    email: email.trim().toLowerCase(),
    expires_at: (expires_at as string | null | undefined) ?? null,
  }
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

  // member_code is random; a collision is a unique violation on the code, retried. One on
  // the email means they are already on the roster.
  let member: Record<string, unknown> | null = null
  for (let attempt = 0; attempt < 3 && !member; attempt++) {
    const { data, error } = await service.from('members').insert(input).select(MEMBER_FIELDS).single()
    if (!error) member = data
    else if (error.code === '23505' && error.message.includes('email')) {
      return json(409, { error: 'already on the roster' })
    } else if (error.code !== '23505') {
      return json(500, { error: 'could not add member' })
    }
  }
  if (!member) return json(500, { error: 'could not add member' })

  // Land on /setup when we know the app's origin; GoTrue checks it against the redirect
  // allow-list and falls back to site_url, where the route guard sends an invited member
  // to /setup anyway.
  const origin = req.headers.get('Origin')
  const redirectTo = origin && /^https?:\/\//.test(origin) ? `${origin}/setup` : undefined

  // full_name goes into the auth user's metadata only so the invite email can greet them.
  const invite = await service.auth.admin.inviteUserByEmail(input.email, {
    redirectTo,
    data: { full_name: input.full_name },
  })
  let sent = !invite.error

  // The address already has a confirmed account (they signed in before being added). An
  // invite cannot be sent to it, but a sign-in link can, and the members trigger has
  // already bound the row, so the link lands them in setup all the same.
  if (invite.error?.code === 'email_exists') {
    const anon = createClient(SUPABASE_URL, ANON_KEY, {
      auth: { persistSession: false, autoRefreshToken: false },
    })
    const otp = await anon.auth.signInWithOtp({
      email: input.email,
      options: { shouldCreateUser: false, emailRedirectTo: redirectTo },
    })
    sent = !otp.error
  }

  // No email, no member: an invited row nobody was told about is a roster entry that can
  // never finish setup. Remove it so the admin can simply try again.
  if (!sent) {
    await service.from('members').delete().eq('id', member.id)
    return json(502, { error: 'the setup email could not be sent' })
  }

  return json(201, { member })
})
