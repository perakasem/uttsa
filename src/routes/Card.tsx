import { useAuth } from '../auth/AuthProvider'

/* `/` — the member card. Gate 3: name, member code, rotating QR, active/inactive state,
 * and the "Redeemed" button (M2, M6). Gate 2 only needs it to exist behind the guard, and
 * a way to sign out (not designed). */
export default function Card() {
  const { state, signOut } = useAuth()
  const member = state.status === 'signed-in' ? state.member : null
  return (
    <main>
      <h1>{member?.full_name}</h1>
      <p className="placeholder">
        {member?.member_code} · {member?.status}. Gate 3 builds this screen.
      </p>
      <button type="button" onClick={() => void signOut()}>
        Sign out
      </button>
    </main>
  )
}
