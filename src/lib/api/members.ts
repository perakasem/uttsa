import type { Database } from '../database.types'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* Admin: the roster. */

export type RosterMember = Pick<
  Database['public']['Tables']['members']['Row'],
  'id' | 'member_code' | 'full_name' | 'email' | 'status' | 'expires_at' | 'created_at'
>

export async function listMembers(): Promise<RosterMember[]> {
  const { data, error } = await supabase
    .from('members')
    .select('id, member_code, full_name, email, status, expires_at, created_at')
    .order('created_at', { ascending: false })
  if (error) throw new ApiError(error.message, error.code)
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

async function errorMessage(error: unknown): Promise<string> {
  const context = (error as { context?: Response } | null)?.context
  try {
    const body = (await context?.clone().json()) as { error?: string } | undefined
    if (body?.error) return body.error
  } catch {
    // not JSON
  }
  return error instanceof Error ? error.message : 'something went wrong'
}
