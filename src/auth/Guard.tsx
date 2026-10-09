import type { ReactNode } from 'react'
import { Navigate } from 'react-router-dom'

import { Unavailable, Waiting } from '../components/Status'
import { useAuth } from './AuthProvider'
import type { AuthState, Decision } from './routing'

/* Applies a decision from routing.ts. The only component that redirects on auth. */
export function Guard<View extends string>({
  decide,
  children,
}: {
  decide: (state: AuthState) => Decision<View>
  children: (view: View) => ReactNode
}) {
  const { state } = useAuth()
  const decision = decide(state)
  switch (decision.kind) {
    case 'wait':
      return <Waiting />
    case 'redirect':
      return <Navigate to={decision.to} replace />
    case 'render':
      return decision.view === 'unavailable' ? <Unavailable /> : <>{children(decision.view as View)}</>
  }
}
