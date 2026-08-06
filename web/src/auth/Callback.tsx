/** OAuth / magic-link landing. supabase-js redeems the code; the guard does the routing. */
import { useEffect } from "react";
import { useNavigate } from "react-router-dom";

import { useSession } from "./SessionProvider";

export function Callback() {
  const { session, loading } = useSession();
  const navigate = useNavigate();

  useEffect(() => {
    if (loading) return;
    // "/" is guarded: it resolves the destination from GET /me rather than guessing here.
    navigate(session ? "/" : "/signin", { replace: true });
  }, [session, loading, navigate]);

  return <p>Signing you in…</p>;
}
