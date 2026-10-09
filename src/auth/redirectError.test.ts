import { describe, expect, it } from 'vitest'

import { readAuthRedirectError, withoutAuthError } from './redirectError'

const base = 'http://127.0.0.1:3000'

describe('readAuthRedirectError', () => {
  it.each([
    [`${base}/?error=access_denied&error_code=signup_disabled&error_description=Signups+not+allowed`, 'not-a-member'],
    [`${base}/#error=access_denied&error_code=signup_disabled`, 'not-a-member'],
    [`${base}/setup#error=server_error&error_code=identity_already_exists`, 'google-in-use'],
    [`${base}/setup#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired`, 'link-expired'],
    [`${base}/?error=access_denied&error_description=user+cancelled`, 'failed'],
  ])('%s -> %s', (href, notice) => {
    expect(readAuthRedirectError(href)).toBe(notice)
  })

  it('ignores a normal URL, and a successful token fragment', () => {
    expect(readAuthRedirectError(`${base}/`)).toBeNull()
    expect(readAuthRedirectError(`${base}/setup#access_token=abc&type=invite`)).toBeNull()
    expect(readAuthRedirectError('')).toBeNull()
  })
})

describe('withoutAuthError', () => {
  it('strips error params and keeps the rest', () => {
    expect(withoutAuthError(`${base}/login?x=1&error=a&error_code=b&error_description=c`)).toBe(`${base}/login?x=1`)
    expect(withoutAuthError(`${base}/setup#error=a&error_code=b`)).toBe(`${base}/setup`)
  })
})
