import { execFileSync, execSync } from 'node:child_process'
import { createHash, randomBytes, randomUUID } from 'node:crypto'

import { createClient, type SupabaseClient } from '@supabase/supabase-js'

import { formatCode, secretFromBytea, sign, windowAt, WINDOW_SECONDS } from '../../src/lib/code'
import type { Database } from '../../src/lib/database.types'

/* Database tests run against the local stack through PostgREST — the same door the app
 * uses — so RLS, column grants and function grants are all in play. The service-role
 * client is used only to arrange and inspect, never as the actor under test.
 *
 * The local database is not reset between runs. Every helper makes fresh rows with random
 * codes and emails, and assertions are scoped to those rows, never to global counts. */

type Client = SupabaseClient<Database>
type Status = Database['public']['Enums']['member_status']

const stack = JSON.parse(execSync('supabase status -o json', { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] })) as Record<string, string>

const url = stack.API_URL!
const anonKey = stack.ANON_KEY!
const serviceKey = stack.SERVICE_ROLE_KEY!

const noSession = { auth: { persistSession: false, autoRefreshToken: false } }

export const functionsUrl = `${url}/functions/v1`
export const anonKeyForTests = anonKey
const mailpitUrl = stack.MAILPIT_URL ?? stack.INBUCKET_URL!

/* Messages Mailpit caught for an address, newest first. Polls briefly: GoTrue hands the
 * message to SMTP after the API call returns. */
export async function emailsTo(address: string, { atLeast = 1, timeoutMs = 5000 } = {}) {
  type Summary = { ID: string; Subject: string; To: { Address: string }[] }
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const res = await fetch(`${mailpitUrl}/api/v1/search?query=${encodeURIComponent(`to:"${address}"`)}`)
    const { messages } = (await res.json()) as { messages: Summary[] | null }
    if ((messages?.length ?? 0) >= atLeast || Date.now() > deadline) return messages ?? []
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
}

export async function emailBody(id: string): Promise<string> {
  const res = await fetch(`${mailpitUrl}/api/v1/message/${id}`)
  const message = (await res.json()) as { HTML: string; Text: string }
  return message.HTML || message.Text
}

export const service: Client = createClient<Database>(url, serviceKey, noSession)
export const anon: Client = createClient<Database>(url, anonKey, noSession)

const ALPHABET = '23456789ABCDEFGHJKMNPQRSTUVWXYZ'

function randomCode(): string {
  const bytes = randomBytes(5)
  return 'M-' + Array.from(bytes, (b) => ALPHABET[b % ALPHABET.length]).join('')
}

function unique(prefix: string): string {
  return `${prefix}-${randomUUID().replaceAll('-', '')}`
}

/* Direct SQL, for fixtures PostgREST cannot reach (the `auth` schema). Arrange-only: never
 * the actor under test. Values are passed as psql variables, so nothing is interpolated
 * into SQL text. */
export function sql(statement: string, vars: Record<string, string> = {}): string {
  const args = Object.entries(vars).flatMap(([k, v]) => ['-v', `${k}=${v}`])
  return execFileSync('docker', ['exec', '-i', 'supabase_db_uttsa', 'psql', '-U', 'postgres', '-At', '-v', 'ON_ERROR_STOP=1', ...args], {
    input: statement,
    encoding: 'utf8',
  }).trim()
}

/* What a completed Google round trip leaves behind: an identity row for the provider. */
export function linkGoogleIdentity(userId: string): void {
  sql(
    `insert into auth.identities (provider_id, user_id, identity_data, provider, created_at, updated_at)
     values (:'pid', :'uid', jsonb_build_object('sub', :'pid'), 'google', now(), now());`,
    { pid: `google-${randomUUID()}`, uid: userId },
  )
}

export function sha256Hex(text: string): string {
  return createHash('sha256').update(text, 'utf8').digest('hex')
}

export type TestPartner = { id: string; token: string; rewardId: string; rewardTitle: string }

export async function newPartner(): Promise<TestPartner> {
  const token = unique('token')
  const { data: partner, error } = await service
    .from('partners')
    .insert({ name: unique('partner'), link_token_hash: sha256Hex(token) })
    .select('id')
    .single()
  if (error) throw error
  const rewardTitle = unique('reward')
  const { data: reward, error: rewardError } = await service
    .from('rewards')
    .insert({ partner_id: partner.id, title: rewardTitle })
    .select('id')
    .single()
  if (rewardError) throw rewardError
  return { id: partner.id, token, rewardId: reward.id, rewardTitle }
}

export type TestMember = {
  id: string
  code: string
  name: string
  secret: Uint8Array
  email: string
  /** Present only when created with `signedIn: true`. */
  authUserId?: string
  /** Signed in as this member. Present only when created with `signedIn: true`. */
  client?: Client
}

/* `details: false` leaves out what setup asks for (level, institution, major), as for a
 * member added before gate 7 or one who has not saved their details yet. */
export async function newMember(
  options: { status?: Status; expiresAt?: string | null; signedIn?: boolean; details?: boolean } = {},
): Promise<TestMember> {
  const email = `${unique('member')}@test.invalid`
  let authUserId: string | null = null
  let client: Client | undefined

  if (options.signedIn) {
    const created = await service.auth.admin.createUser({ email, email_confirm: true })
    if (created.error) throw created.error
    authUserId = created.data.user.id
    client = await signIn(email)
  }

  for (let attempt = 0; ; attempt++) {
    const name = unique('Name')
    const code = randomCode()
    const { data, error } = await service
      .from('members')
      .insert({
        member_code: code,
        full_name: name,
        email,
        status: options.status ?? 'active',
        expires_at: options.expiresAt ?? null,
        auth_user_id: authUserId,
        ...(options.details !== false && { level: 'undergrad', institution: 'utsg', major: 'Test Studies' }),
      })
      .select('id')
      .single()
    if (error?.code === '23505' && attempt < 5) continue
    if (error) throw error
    return { id: data.id, code, name, email, secret: await secretOf(data.id), authUserId: authUserId ?? undefined, client }
  }
}

export function uniqueEmail(prefix = 'person'): string {
  return `${unique(prefix)}@test.invalid`
}

export async function newAdmin(): Promise<Client> {
  const email = `${unique('admin')}@test.invalid`
  const created = await service.auth.admin.createUser({ email, email_confirm: true })
  if (created.error) throw created.error
  const { error } = await service.from('admins').insert({ auth_user_id: created.data.user.id })
  if (error) throw error
  return signIn(email)
}

/* Magic-link sign-in without email: mint the link server-side, redeem its token hash.
 * No passwords anywhere, tests included. */
export async function signIn(email: string): Promise<Client> {
  const link = await service.auth.admin.generateLink({ type: 'magiclink', email })
  if (link.error) throw link.error
  const client = createClient<Database>(url, anonKey, noSession)
  const { error } = await client.auth.verifyOtp({
    token_hash: link.data.properties.hashed_token,
    type: 'email',
  })
  if (error) throw error
  return client
}

export async function secretOf(memberId: string): Promise<Uint8Array> {
  const { data, error } = await service
    .from('member_secrets')
    .select('secret')
    .eq('member_id', memberId)
    .single()
  if (error) throw error
  return secretFromBytea(data.secret as unknown as string)
}

export function currentWindow(): number {
  return windowAt(Date.now())
}

export async function codeFor(member: TestMember, window = currentWindow()): Promise<string> {
  return formatCode(member.code, await sign(member.secret, member.code, window))
}

/* The server computes its own window from its own clock. A test that depends on which
 * window "now" is waits until it is at least 3 s clear of a boundary, so test and server
 * cannot straddle one. */
export async function awayFromBoundary(): Promise<void> {
  const into = (Date.now() / 1000) % WINDOW_SECONDS
  if (into < 3) await sleep((3 - into) * 1000)
  else if (into > WINDOW_SECONDS - 3) await sleep((WINDOW_SECONDS - into + 3) * 1000)
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export async function redemptionsFor(memberId: string) {
  const { data, error } = await service
    .from('redemptions')
    .select('*')
    .eq('member_id', memberId)
    .order('created_at')
  if (error) throw error
  return data
}

export async function redemptionsAtPartner(partnerId: string) {
  const { data, error } = await service
    .from('redemptions')
    .select('*')
    .eq('partner_id', partnerId)
    .order('created_at')
  if (error) throw error
  return data
}
