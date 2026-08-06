/**
 * Claim a RoleInvite (F-AUTH-05).
 *
 * The recipient must be signed in as the invited address; the API enforces that and
 * returns 403 otherwise, leaving the invite claimable by its rightful owner.
 */
import { useEffect, useRef, useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";

import { api, ApiError, newIdempotencyKey } from "../api/client";
import { useSession } from "../auth/SessionProvider";

export function Claim() {
  const [params] = useSearchParams();
  const { session, loading } = useSession();
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const token = params.get("token");
  // One key for this mounted claim, so StrictMode's double-invoke (and any retry) replays
  // the first response instead of racing itself into "claimed" plus "already claimed".
  const idempotencyKey = useRef(newIdempotencyKey());

  useEffect(() => {
    if (!session || !token) return;
    let cancelled = false;
    api
      .claimInvite(token, idempotencyKey.current)
      .then((claimed) => {
        if (!cancelled) {
          setError(null);
          setResult(claimed.granted_role);
        }
      })
      .catch((caught: ApiError) => !cancelled && setError(caught.message));
    return () => {
      cancelled = true;
    };
  }, [session, token]);

  if (loading) return <p>Loading…</p>;
  if (!token) return <p>This claim link is incomplete.</p>;
  // Sign in first, then come back — the link survives the round trip.
  if (!session) {
    return <Navigate to="/signin" replace state={{ from: `/claim?token=${token}` }} />;
  }

  return (
    <main>
      <h1>Role invitation</h1>
      {result && <p>You are now {result}. </p>}
      {error && <p role="alert">{error}</p>}
      {!result && !error && <p>Claiming…</p>}
    </main>
  );
}
