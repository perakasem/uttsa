import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

import type { User } from '@supabase/supabase-js'

import { avatarUrl, fetchIsAdmin, fetchOwnMember, signOut as apiSignOut } from '../lib/api/auth'
import { forgetAllSecrets } from '../lib/api/card'
import { forgetCache } from '../lib/cache'
import { initialUrl, supabase } from '../lib/supabase'
import { readAuthRedirectError, withoutAuthError, type AuthNotice } from './redirectError'
import type { AuthState } from './routing'

type AuthContextValue = {
  state: AuthState
  /** Re-read the member row and admin flag, e.g. after setup completes. */
  refresh: () => void
  signOut: () => Promise<void>
  clearNotice: () => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

// Read once, before anything can navigate: the error lives only in the landing URL.
const landingNotice = readAuthRedirectError(initialUrl)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<{ userId: string; email: string; avatarUrl: string | null } | null | undefined>(
    undefined,
  )
  const [state, setState] = useState<AuthState>({ status: 'loading' })
  const [notice, setNotice] = useState<AuthNotice | null>(landingNotice)
  const [generation, setGeneration] = useState(0)

  useEffect(() => {
    if (landingNotice) window.history.replaceState(null, '', withoutAuthError(window.location.href))
  }, [])

  // Session: from storage on load (M1: a returning member never sees a login screen),
  // then every change. The callback only records the user; it must not call Supabase
  // itself, which can deadlock the auth client's internal lock.
  useEffect(() => {
    const apply = (s: { user: User } | null) =>
      setSession(s ? { userId: s.user.id, email: s.user.email ?? '', avatarUrl: avatarUrl(s.user) } : null)
    void supabase.auth.getSession().then(({ data }) => apply(data.session))
    const { data } = supabase.auth.onAuthStateChange((_event, s) => apply(s))
    return () => data.subscription.unsubscribe()
  }, [])

  const userId = session?.userId
  const email = session?.email ?? ''
  const avatar = session?.avatarUrl ?? null

  useEffect(() => {
    if (session === undefined) return
    if (session === null) {
      setState({ status: 'signed-out', notice })
      return
    }
    let cancelled = false
    setState({ status: 'loading' })
    Promise.all([fetchOwnMember(session.userId), fetchIsAdmin()])
      .then(([member, isAdmin]) => {
        if (!cancelled) setState({ status: 'signed-in', email, avatarUrl: avatar, member, isAdmin, notice })
      })
      .catch(() => {
        if (!cancelled) setState({ status: 'unavailable' })
      })
    return () => {
      cancelled = true
    }
    // Keyed on the user, not the session object: a token refresh is not a new person.
  }, [userId, session === null, generation, notice])

  const refresh = useCallback(() => setGeneration((g) => g + 1), [])
  const clearNotice = useCallback(() => setNotice(null), [])
  const signOut = useCallback(async () => {
    setNotice(null)
    // First, so a failed sign-out still leaves no secret behind on the device.
    forgetAllSecrets()
    forgetCache()
    await apiSignOut()
  }, [])

  const value = useMemo(() => ({ state, refresh, signOut, clearNotice }), [state, refresh, signOut, clearNotice])
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth outside AuthProvider')
  return value
}

/** The notice carried by the current state, if any. */
export function noticeOf(state: AuthState): AuthNotice | null {
  return state.status === 'signed-out' || state.status === 'signed-in' ? state.notice : null
}
