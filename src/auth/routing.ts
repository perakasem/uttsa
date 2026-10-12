import type { Member } from '../lib/api/auth'
import { remedyFor } from '../lib/cardState'
import type { AuthNotice } from './redirectError'

/* Every route-guard decision in the app, as pure functions of the auth state. Pages ask
 * here; nothing else branches on session, member status or admin. */

export type AuthState =
  | { status: 'loading' }
  | { status: 'signed-out'; notice: AuthNotice | null }
  | {
      status: 'signed-in'
      email: string
      /** The Google profile photo, or null without one. */
      avatarUrl: string | null
      member: Member | null
      isAdmin: boolean
      notice: AuthNotice | null
    }
  /** Signed in, but the member row or admin check could not be loaded (offline, outage).
   *  Never collapsed into "not a member": that would tell a member they are not one. */
  | { status: 'unavailable' }

export type Decision<View extends string> =
  | { kind: 'wait' }
  | { kind: 'redirect'; to: string }
  | { kind: 'render'; view: View | 'unavailable' }

const wait = { kind: 'wait' } as const
const redirect = (to: string) => ({ kind: 'redirect', to }) as const
const render = <V extends string>(view: V | 'unavailable') => ({ kind: 'render', view }) as const

/* `/`, `/rewards`, `/profile`, `/bill/:id`. Active and inactive members both get in: the
 * card shows the inactive state itself (M2). */
export function decideMemberArea(state: AuthState): Decision<'app'> {
  switch (state.status) {
    case 'loading':
      return wait
    case 'unavailable':
      return render('unavailable')
    case 'signed-out':
      return redirect('/login')
    case 'signed-in':
      if (!state.member) return redirect(state.isAdmin ? '/admin' : '/login')
      if (state.member.status === 'invited') return redirect('/setup')
      return render('app')
  }
}

/* `/login`. "Not a member yet" is shown for a Google account that GoTrue refused (signed
 * out, with the notice) and for a session with no roster row (an account that predates its
 * member row being removed). Nothing else is shown in that state (ARCHITECTURE "Auth"). */
export function decideLogin(state: AuthState): Decision<'sign-in' | 'not-a-member'> {
  switch (state.status) {
    case 'loading':
      return wait
    case 'unavailable':
      return render('unavailable')
    case 'signed-out':
      return render(state.notice === 'not-a-member' ? 'not-a-member' : 'sign-in')
    case 'signed-in':
      if (state.member?.status === 'invited') return redirect('/setup')
      if (state.member) return redirect('/')
      if (state.isAdmin) return redirect('/admin')
      return render('not-a-member')
  }
}

/* `/setup`. Reached from the invite link, which signs the person in. */
export function decideSetup(state: AuthState): Decision<'form' | 'no-session'> {
  switch (state.status) {
    case 'loading':
      return wait
    case 'unavailable':
      return render('unavailable')
    case 'signed-out':
      return render('no-session')
    case 'signed-in':
      if (!state.member) return redirect('/login')
      if (state.member.status !== 'invited') return redirect('/')
      return render('form')
  }
}

/* `/join`. Public: anyone not yet a member sees the request form, including a Google
 * account that was refused at sign-in. A signed-in member whose membership expired sees it
 * as a renewal ('renew': their own details, sent as a renewal). Anyone else on the roster
 * is sent where they belong: a current or deactivated member to the card (which tells a
 * deactivated one to contact an organiser), an invited one to setup. */
export function decideJoin(state: AuthState, now = Date.now()): Decision<'form' | 'renew'> {
  switch (state.status) {
    case 'loading':
      return wait
    case 'unavailable':
    case 'signed-out':
      return render('form')
    case 'signed-in':
      if (state.member?.status === 'invited') return redirect('/setup')
      if (state.member && remedyFor(state.member, now) === 'renew') return render('renew')
      if (state.member) return redirect('/')
      return render('form')
  }
}

/* `/admin`. Signed-out and non-admin both see the admin sign-in; the second with the
 * "isn't an admin" alert. */
export function decideAdmin(state: AuthState): Decision<'sign-in' | 'denied' | 'app'> {
  switch (state.status) {
    case 'loading':
      return wait
    case 'unavailable':
      return render('unavailable')
    case 'signed-out':
      return render(state.notice === 'not-a-member' ? 'denied' : 'sign-in')
    case 'signed-in':
      return render(state.isAdmin ? 'app' : 'denied')
  }
}
