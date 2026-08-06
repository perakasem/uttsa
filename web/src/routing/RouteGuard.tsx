/**
 * The route guard (F-APP-09).
 *
 * Every authenticated load routes on ONE call to GET /me. This function is the only place
 * that decision is made — if a second component starts branching on `role` or
 * `application_status`, the two will disagree and a rejected applicant will end up looking
 * at the member portal. Add a case here instead.
 */
import { useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type { Me } from "../api/client";
import { useSession } from "../auth/SessionProvider";

export function destinationFor(me: Me): string {
  if (me.application_status === null) return "/apply";
  if (me.application_status === "pending" || me.application_status === "rejected") {
    return "/status";
  }
  // approved — including `expired`, which lands on a read-only portal.
  return "/portal";
}

export function RouteGuard({ children }: { children: React.ReactNode }) {
  const { session, loading } = useSession();
  const location = useLocation();
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    api
      .me()
      .then((next) => !cancelled && setMe(next))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [session]);

  if (loading) return <p>Loading…</p>;
  if (!session) return <Navigate to="/signin" replace state={{ from: location.pathname }} />;
  if (failed) return <p>Could not reach the portal. Try again shortly.</p>;
  if (!me) return <p>Loading…</p>;

  const destination = destinationFor(me);
  if (location.pathname !== destination && !location.pathname.startsWith("/profile")) {
    return <Navigate to={destination} replace />;
  }
  return <>{children}</>;
}
