/**
 * The Supabase client. Authentication only.
 *
 * The browser never talks to PostgREST — no `.from(...)`, no `.rpc(...)`, ever. All data
 * goes through FastAPI, which is where authorization lives (PRD §16). A repo test fails
 * the build if a data call appears anywhere under src/.
 */
import { createClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

if (!url || !anonKey) {
  throw new Error("VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY are required");
}

export const supabase = createClient(url, anonKey, {
  auth: {
    // The scanner must survive a whole event on flaky venue wifi: refresh before doors,
    // not at the door (F-AUTH-04). Rotation is configured server-side.
    autoRefreshToken: true,
    persistSession: true,
    detectSessionInUrl: true,
    flowType: "pkce",
  },
});
