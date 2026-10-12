import type { User } from '@supabase/supabase-js'

import type { Database } from '../database.types'
import type { Institution, Level } from '../institutions'
import { supabase } from '../supabase'

/* Sign-in, setup and session. The only module that touches `supabase.auth`. */

export type Member = Pick<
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
  | 'renewed_at'
  | 'expires_at'
  | 'created_at'
>

export class ApiError extends Error {
  readonly code: string | undefined

  constructor(message: string, code?: string) {
    super(message)
    this.code = code
  }
}

function fail(error: { message: string; code?: string }): never {
  throw new ApiError(error.message, error.code)
}

function urlFor(path: string): string {
  return new URL(path, window.location.origin).toString()
}

/* Google is the only provider (PRD decision 9). `returnTo` is where the redirect lands:
 * `/` for members, `/admin` for the admin sign-in. Signups are disabled, so a Google
 * account that is not on the roster comes back with `signup_disabled` instead of a
 * session (see readAuthRedirectError).
 *
 * `chooseAccount` makes Google show its account chooser instead of reusing the browser's
 * current Google session. The admin sign-in sets it: organisers often have a personal and
 * an organiser account in the same browser, and a silent pick of the wrong one lands on
 * "isn't an admin". Members keep the one-tap default. */
export async function signInWithGoogle(returnTo: string, { chooseAccount = false } = {}): Promise<void> {
  const { error } = await supabase.auth.signInWithOAuth({
    provider: 'google',
    options: {
      redirectTo: urlFor(returnTo),
      ...(chooseAccount && { queryParams: { prompt: 'select_account' } }),
    },
  })
  if (error) fail(error)
}

/* /setup: connect Google to the invited account (ARCHITECTURE "Auth"). A full-page
 * redirect, back to /setup. Always with Google's account chooser: the account picked here is
 * the one they sign in with from now on, and the browser's current Google session is often
 * not it (an organiser's admin account, a shared laptop). A silent pick of an account
 * already in use ends in "already in use". */
export async function connectGoogle(): Promise<void> {
  const { error } = await supabase.auth.linkIdentity({
    provider: 'google',
    options: { redirectTo: urlFor('/setup'), queryParams: { prompt: 'select_account' } },
  })
  if (error) fail(error)
}

export async function signOut(): Promise<void> {
  const { error } = await supabase.auth.signOut()
  if (error) fail(error)
}

/* The Google profile photo, if the account has Google connected. A member who signed in
 * with Google has it in user_metadata; one who connected Google at /setup (linkIdentity)
 * may only have it on the Google identity. Null for an emailed-link-only account. */
export function avatarUrl(user: Pick<User, 'user_metadata' | 'identities'>): string | null {
  const google = user.identities?.find((identity) => identity.provider === 'google')?.identity_data
  const url = [user.user_metadata, google].flatMap((data) => [data?.avatar_url, data?.picture]).find(Boolean)
  return typeof url === 'string' ? url : null
}

export async function currentUser(): Promise<User | null> {
  const { data } = await supabase.auth.getUser()
  return data.user
}

export function hasGoogle(user: User | null): boolean {
  return user?.identities?.some((identity) => identity.provider === 'google') ?? false
}

const MEMBER_COLUMNS =
  'id, member_code, full_name, preferred_name, email, status, level, institution, institution_other, major, marketing_consent_at, renewed_at, expires_at, created_at'

export async function fetchOwnMember(userId: string): Promise<Member | null> {
  // Filtered by auth_user_id, not left to RLS: an admin can read every row.
  const { data, error } = await supabase
    .from('members')
    .select(MEMBER_COLUMNS)
    .eq('auth_user_id', userId)
    .maybeSingle()
  if (error) fail(error)
  return data
}

export async function fetchIsAdmin(): Promise<boolean> {
  const { data, error } = await supabase.rpc('is_admin')
  if (error) fail(error)
  return data === true
}

export type SetupDetails = {
  fullName: string
  preferredName: string
  level: Level
  institution: Institution
  institutionOther: string
  major: string
  marketingOptIn: boolean
}

export async function saveSetupDetails(details: SetupDetails): Promise<void> {
  const { error } = await supabase.rpc('save_setup_details', {
    p_full_name: details.fullName,
    p_preferred_name: details.preferredName,
    p_level: details.level,
    p_institution: details.institution,
    p_institution_other: details.institution === 'other' ? details.institutionOther : '',
    p_major: details.major,
    p_marketing_opt_in: details.marketingOptIn,
  })
  if (error) fail(error)
}

export async function completeSetup(): Promise<void> {
  const { error } = await supabase.rpc('complete_setup')
  if (error) fail(error)
}
