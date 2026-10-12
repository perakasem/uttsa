import { describe, expect, it } from 'vitest'

import type { Member } from '../lib/api/auth'
import { decideAdmin, decideJoin, decideLogin, decideMemberArea, decideSetup, type AuthState } from './routing'

function member(status: Member['status']): Member {
  return { id: 'm', member_code: 'M-23456', full_name: 'N', email: 'n@x.co', status, expires_at: null, created_at: '2025-09-01T00:00:00Z', preferred_name: null, level: null, institution: null, institution_other: null, major: null, marketing_consent_at: null, renewed_at: null }
}

const loading: AuthState = { status: 'loading' }
const unavailable: AuthState = { status: 'unavailable' }
const signedOut: AuthState = { status: 'signed-out', notice: null }
const refused: AuthState = { status: 'signed-out', notice: 'not-a-member' }
const signedIn = (m: Member | null, isAdmin = false): AuthState => ({
  status: 'signed-in',
  email: 'n@x.co',
  avatarUrl: null,
  member: m,
  isAdmin,
  notice: null,
})

describe('member area', () => {
  it.each([
    ['loading', loading, { kind: 'wait' }],
    ['unavailable', unavailable, { kind: 'render', view: 'unavailable' }],
    ['signed out', signedOut, { kind: 'redirect', to: '/login' }],
    ['no roster row', signedIn(null), { kind: 'redirect', to: '/login' }],
    ['admin, no roster row', signedIn(null, true), { kind: 'redirect', to: '/admin' }],
    ['invited', signedIn(member('invited')), { kind: 'redirect', to: '/setup' }],
    ['active', signedIn(member('active')), { kind: 'render', view: 'app' }],
    ['inactive (card shows it)', signedIn(member('inactive')), { kind: 'render', view: 'app' }],
    ['admin who is a member', signedIn(member('active'), true), { kind: 'render', view: 'app' }],
  ])('%s', (_label, state, decision) => {
    expect(decideMemberArea(state)).toEqual(decision)
  })
})

describe('/login', () => {
  it.each([
    ['signed out', signedOut, { kind: 'render', view: 'sign-in' }],
    ['Google account refused at sign-in', refused, { kind: 'render', view: 'not-a-member' }],
    ['session with no roster row', signedIn(null), { kind: 'render', view: 'not-a-member' }],
    ['admin with no roster row', signedIn(null, true), { kind: 'redirect', to: '/admin' }],
    ['invited', signedIn(member('invited')), { kind: 'redirect', to: '/setup' }],
    ['active', signedIn(member('active')), { kind: 'redirect', to: '/' }],
    ['inactive', signedIn(member('inactive')), { kind: 'redirect', to: '/' }],
  ])('%s', (_label, state, decision) => {
    expect(decideLogin(state)).toEqual(decision)
  })
})

describe('/setup', () => {
  it.each([
    ['no session (expired invite)', signedOut, { kind: 'render', view: 'no-session' }],
    ['no roster row', signedIn(null), { kind: 'redirect', to: '/login' }],
    ['invited', signedIn(member('invited')), { kind: 'render', view: 'form' }],
    ['already active', signedIn(member('active')), { kind: 'redirect', to: '/' }],
    ['inactive: setup cannot reactivate', signedIn(member('inactive')), { kind: 'redirect', to: '/' }],
  ])('%s', (_label, state, decision) => {
    expect(decideSetup(state)).toEqual(decision)
  })
})

describe('/join', () => {
  it.each([
    ['signed out', signedOut, { kind: 'render', view: 'form' }],
    ['Google account refused at sign-in', refused, { kind: 'render', view: 'form' }],
    ['session with no roster row', signedIn(null), { kind: 'render', view: 'form' }],
    ['unavailable: the form needs no session', unavailable, { kind: 'render', view: 'form' }],
    ['invited', signedIn(member('invited')), { kind: 'redirect', to: '/setup' }],
    ['active', signedIn(member('active')), { kind: 'redirect', to: '/' }],
    ['deactivated: the card says to contact an organiser', signedIn(member('inactive')), { kind: 'redirect', to: '/' }],
    [
      'expired: renew',
      signedIn({ ...member('active'), expires_at: '2020-01-01T00:00:00Z' }),
      { kind: 'render', view: 'renew' },
    ],
  ])('%s', (_label, state, decision) => {
    expect(decideJoin(state)).toEqual(decision)
  })
})

describe('/admin', () => {
  it.each([
    ['signed out', signedOut, { kind: 'render', view: 'sign-in' }],
    ['Google account refused', refused, { kind: 'render', view: 'denied' }],
    ['member, not admin', signedIn(member('active')), { kind: 'render', view: 'denied' }],
    ['admin', signedIn(null, true), { kind: 'render', view: 'app' }],
  ])('%s', (_label, state, decision) => {
    expect(decideAdmin(state)).toEqual(decision)
  })
})
