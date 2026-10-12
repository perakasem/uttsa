import type { Database } from '../database.types'
import type { Institution, Level } from '../institutions'
import { supabase } from '../supabase'
import { ApiError } from './auth'
import { errorMessage, type RosterMember } from './members'

/* Membership requests (PRD M7, A6): the public request at /join, and the admin's list with
 * approve and decline. Approving goes through invite-member, because it sends the invite. */

export type RequestInput = {
  email: string
  fullName: string
  level: Level
  institution: Institution
  institutionOther: string
  major: string
}

/* What became of the request: stored, or why not (PRD M7). `renewal` is stored as a renewal
 * of an expired membership. `deactivated` is a member an admin deactivated: nothing stored,
 * they contact an organiser. `invited` is approved (or added by an admin) but not set
 * up yet. */
export type RequestResult = 'requested' | 'renewal' | 'pending' | 'invited' | 'member' | 'deactivated'

export type RequestOutcome =
  | { ok: true; result: RequestResult }
  | { ok: false; reason: 'invalid' | 'busy' | 'failed' }

const RESULTS: readonly string[] = [
  'requested',
  'renewal',
  'pending',
  'invited',
  'member',
  'deactivated',
] satisfies RequestResult[]

export async function requestMembership(input: RequestInput): Promise<RequestOutcome> {
  const { data, error } = await supabase.rpc('request_membership', {
    p_email: input.email,
    p_full_name: input.fullName,
    p_level: input.level,
    p_institution: input.institution,
    p_institution_other: input.institution === 'other' ? input.institutionOther : '',
    p_major: input.major,
  })
  if (!error) return RESULTS.includes(data) ? { ok: true, result: data as RequestResult } : { ok: false, reason: 'failed' }
  if (error.code === 'PT422') return { ok: false, reason: 'invalid' }
  if (error.code === 'PT429') return { ok: false, reason: 'busy' }
  return { ok: false, reason: 'failed' }
}

export type MembershipRequest = Pick<
  Database['public']['Tables']['membership_requests']['Row'],
  'id' | 'email' | 'full_name' | 'level' | 'institution' | 'institution_other' | 'major' | 'renewal' | 'created_at'
>

/* Pending requests, oldest first: the order they should be answered in. */
export async function listRequests(): Promise<MembershipRequest[]> {
  const { data, error } = await supabase
    .from('membership_requests')
    .select('id, email, full_name, level, institution, institution_other, major, renewal, created_at')
    .eq('status', 'pending')
    .order('created_at', { ascending: true })
  if (error) throw new ApiError(error.message, error.code)
  return data
}

export type DecisionOutcome =
  | { ok: true; member?: RosterMember; renewed?: boolean }
  | { ok: false; reason: 'already-on-roster' | 'not-pending' | 'not-sent' | 'forbidden' | 'failed'; message: string }

export async function approveRequest(id: string): Promise<DecisionOutcome> {
  const { data, error } = await supabase.functions.invoke<{ member: RosterMember; renewed?: boolean }>(
    'invite-member',
    { body: { request_id: id } },
  )
  if (!error && data) return { ok: true, member: data.member, renewed: data.renewed === true }

  const status = (error as { context?: Response } | null)?.context?.status
  const message = await errorMessage(error)
  switch (status) {
    case 409:
      return { ok: false, reason: message.includes('roster') ? 'already-on-roster' : 'not-pending', message }
    case 403:
      return { ok: false, reason: 'forbidden', message }
    case 502:
      return { ok: false, reason: 'not-sent', message }
    default:
      return { ok: false, reason: 'failed', message }
  }
}

export async function declineRequest(id: string): Promise<DecisionOutcome> {
  const { error } = await supabase.rpc('decline_membership_request', { p_request_id: id })
  if (!error) return { ok: true }
  if (error.code === 'PT404') return { ok: false, reason: 'not-pending', message: error.message }
  if (error.code === 'PT403') return { ok: false, reason: 'forbidden', message: error.message }
  return { ok: false, reason: 'failed', message: error.message }
}
