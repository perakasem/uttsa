import type { User } from '@supabase/supabase-js'

import type { Database } from '../database.types'
import { supabase } from '../supabase'

/* Sign-in, setup and session. The only module that touches `supabase.auth`. */

export type Member = Pick<
  Database['public']['Tables']['members']['Row'],
  'id' | 'member_code' | 'full_name' | 'email' | 'status' | 'expires_at'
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

/* The emailed-link fallback on /login. Never creates an account, and never says whether
 * the address is on the roster: the caller shows the same message either way. Only a
 * rate limit is surfaced, because it says nothing about the address. */
export async function sendSignInLink(email: string): Promise<'sent' | 'rate-limited'> {
  const { error } = await supabase.auth.signInWithOtp({
    email: email.trim().toLowerCase(),
    options: { shouldCreateUser: false, emailRedirectTo: urlFor('/') },
  })
  if (error?.status === 429) return 'rate-limited'
  return 'sent'
}

/* /setup: connect Google to the invited account (ARCHITECTURE "Auth"). A full-page
 * redirect, back to /setup. */
export async function connectGoogle(): Promise<void> {
  const { error } = await supabase.auth.linkIdentity({
    provider: 'google',
    options: { redirectTo: urlFor('/setup') },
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

export async function fetchOwnMember(userId: string): Promise<Member | null> {
  // Filtered by auth_user_id, not left to RLS: an admin can read every row.
  const { data, error } = await supabase
    .from('members')
    .select('id, member_code, full_name, email, status, expires_at')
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

export async function saveSetupDetails(fullName: string): Promise<void> {
  const { error } = await supabase.rpc('save_setup_details', { p_full_name: fullName })
  if (error) fail(error)
}

export async function completeSetup(): Promise<void> {
  const { error } = await supabase.rpc('complete_setup')
  if (error) fail(error)
}
