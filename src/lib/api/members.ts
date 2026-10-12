import type { Database } from '../database.types'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* Admin: the roster. */

export type RosterMember = Pick<
  Database['public']['Tables']['members']['Row'],
  | 'id'
  | 'member_code'
  | 'full_name'
  | 'preferred_name'
  | 'email'
  | 'status'
  | 'level'
  | 'institution'
  | 'institution_other'
  | 'major'
  | 'marketing_consent_at'
  | 'expires_at'
  | 'created_at'
>

/* Everything the roster shows, including what they gave when they asked to join or set up. */
const ROSTER_COLUMNS =
  'id, member_code, full_name, preferred_name, email, status, level, institution, institution_other, major, marketing_consent_at, expires_at, created_at'

export async function listMembers(): Promise<RosterMember[]> {
  const { data, error } = await supabase
    .from('members')
    .select(ROSTER_COLUMNS)
    .order('created_at', { ascending: false })
  if (error) throw new ApiError(error.message, error.code)
  return data
}

/* Row actions on the roster. Renaming, (de)activating and renewing are plain updates:
 * admins hold update on full_name, status and expires_at under members_update_admin. */
export async function updateMember(
  id: string,
  changes: { fullName?: string; status?: 'active' | 'inactive'; expiresAt?: string | null },
): Promise<RosterMember> {
  const { data, error } = await supabase
    .from('members')
    .update({
      ...(changes.fullName !== undefined && { full_name: changes.fullName.trim() }),
      ...(changes.status !== undefined && { status: changes.status }),
      ...(changes.expiresAt !== undefined && { expires_at: changes.expiresAt }),
    })
    .eq('id', id)
    .select(ROSTER_COLUMNS)
    .single()
  if (error) throw new ApiError(error.message, error.code)
  return data
}

/* delete_member: gone if they never redeemed; otherwise kept, with their membership ended
 * now, so the redemption log still names them. */
export async function deleteMember(id: string): Promise<'deleted' | 'expired'> {
  const { data, error } = await supabase.rpc('delete_member', { p_member_id: id })
  if (error) throw new ApiError(error.message, error.code)
  if (data !== 'deleted' && data !== 'expired') throw new ApiError(`unexpected result: ${data}`)
  return data
}

export type InviteInput = { fullName: string; email: string; expiresAt: string | null }

export type InviteOutcome =
  | { ok: true; member: RosterMember }
  | { ok: false; reason: 'already-on-roster' | 'invalid' | 'not-sent' | 'forbidden' | 'failed'; message: string }

/* Goes through the invite-member Edge Function, never a direct insert: adding a member
 * must send their setup link (A1), and only the function holds the key that sends it. */
export async function inviteMember(input: InviteInput): Promise<InviteOutcome> {
  const { data, error } = await supabase.functions.invoke<{ member: RosterMember }>('invite-member', {
    body: { full_name: input.fullName, email: input.email, expires_at: input.expiresAt },
  })
  if (!error && data) return { ok: true, member: data.member }

  const status = (error as { context?: Response } | null)?.context?.status
  const message = await errorMessage(error)
  switch (status) {
    case 409:
      return { ok: false, reason: 'already-on-roster', message }
    case 400:
      return { ok: false, reason: 'invalid', message }
    case 403:
      return { ok: false, reason: 'forbidden', message }
    case 502:
      return { ok: false, reason: 'not-sent', message }
    default:
      return { ok: false, reason: 'failed', message }
  }
}

/* The `{ error }` body an Edge Function sends back, or the client's own message. */
export async function errorMessage(error: unknown): Promise<string> {
  const context = (error as { context?: Response } | null)?.context
  try {
    const body = (await context?.clone().json()) as { error?: string } | undefined
    if (body?.error) return body.error
  } catch {
    // not JSON
  }
  return error instanceof Error ? error.message : 'something went wrong'
}
