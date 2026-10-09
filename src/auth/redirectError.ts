/* Errors GoTrue reports by redirecting back to the app with `error_code` in the query or
 * the fragment. Mapped to the few things a person can act on. */

export type AuthNotice =
  /** A Google account with no roster row: signups are disabled, so GoTrue refused it. */
  | 'not-a-member'
  /** /setup: that Google account is already connected to another member. */
  | 'google-in-use'
  /** An invite or sign-in link that was used already or has expired. */
  | 'link-expired'
  /** Anything else, including the person cancelling at Google. */
  | 'failed'

const PARAMS = ['error', 'error_code', 'error_description', 'sb'] as const

export function readAuthRedirectError(href: string): AuthNotice | null {
  if (!href) return null
  const url = new URL(href)
  const fromHash = new URLSearchParams(url.hash.replace(/^#/, ''))
  const get = (key: string) => url.searchParams.get(key) ?? fromHash.get(key)

  const code = get('error_code')
  const error = get('error')
  if (!code && !error) return null

  switch (code) {
    case 'signup_disabled':
      return 'not-a-member'
    case 'identity_already_exists':
      return 'google-in-use'
    case 'otp_expired':
    case 'flow_state_expired':
      return 'link-expired'
    default:
      return 'failed'
  }
}

/* The URL without the error parameters, so a reload does not show the notice again. */
export function withoutAuthError(href: string): string {
  const url = new URL(href)
  for (const key of PARAMS) url.searchParams.delete(key)
  const hash = new URLSearchParams(url.hash.replace(/^#/, ''))
  if (hash.has('error') || hash.has('error_code')) url.hash = ''
  return url.toString()
}
