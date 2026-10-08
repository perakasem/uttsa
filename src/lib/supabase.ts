import { createClient } from '@supabase/supabase-js'

import type { Database } from './database.types'

/* The browser talks to Supabase directly, so the only key here is the anon key and RLS is
 * what protects the data (ARCHITECTURE "Row-level security"). Anything that must be
 * trusted is a `security definer` function, never a client-side check.
 *
 * `Database` makes `from()` and `rpc()` typed: a renamed column or a changed function
 * signature fails `npm run build` rather than at the till. */

const url = import.meta.env.VITE_SUPABASE_URL
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY

if (!url || !anonKey) {
  // Failing loudly beats a client that silently 401s every call.
  throw new Error(
    'VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY must be set. Copy .env.example to .env ' +
      'and fill it in from `supabase status`.',
  )
}

export const supabase = createClient<Database>(url, anonKey, {
  auth: {
    // M1: the session persists so a returning member lands on the card with zero taps.
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: true,
  },
})
