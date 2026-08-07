/**
 * The route guard (F-APP-09).
 *
 * Every authenticated load routes on ONE call to GET /me. This file is the only place that
 * decision is made — if a second component starts branching on `role` or
 * `application_status`, the two will disagree and a rejected applicant will end up looking
 * at the member portal. Add a case here instead (enforced by tests/test_frontend_guards.py).
 *
 * Pages that need the fetched identity read it from `useMe()` rather than calling /me
 * again: one call, one decision, and the pages get prefill for free.
 */
import { createContext, useContext, useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type { Me } from "../api/client";
import { useSession } from "../auth/SessionProvider";

interface MeState {
  me: Me;
  /** An expired term makes the portal read-only (F-MEM-05) — renewal stays available. */
  readOnly: boolean;
  refresh: () => void;
}

const MeContext = createContext<MeState | null>(null);

export function useMe(): MeState {
  const context = useContext(MeContext);
  if (!context) throw new Error("useMe must be used inside a RouteGuard");
  return context;
}

/** Roles that carry privilege. Held by invite (F-AUTH-05), never by application. */
const PRIVILEGED = ["exec", "finance_officer", "admin"];

export function destinationFor(me: Me): string {
  // A privileged account was provisioned by RoleInvite and has no application and never
  // will (F-AUTH-13 makes the same point about the purge). Routing on
  // `application_status === null` alone would send the exec team to /apply.
  const privileged = me.roles.some((role) => PRIVILEGED.includes(role));
  if (privileged) {
    if (me.roles.includes("member")) return "/portal";
    // Roles are a set, not a ladder: `finance_officer` is independent of `exec`, and the
    // review queue is exec/admin only. A privileged account that is neither holds finance
    // and nothing else, so sending it to /exec/applications sends it to a 403.
    const reviewer = me.roles.includes("exec") || me.roles.includes("admin");
    return reviewer ? "/exec/applications" : "/exec/finance";
  }

  if (me.application_status === null) return "/apply";
  if (me.application_status === "pending" || me.application_status === "rejected") {
    return "/status";
  }
  // approved — including `expired`, which lands on a read-only portal.
  return "/portal";
}

/**
 * Areas a signed-in user may reach beyond their home destination.
 *
 * `privileged` is the whole exec surface: an exec landing on /exec/applications must be able
 * to walk to /exec/events without being bounced home. Members get the event list, which is
 * read-only and which the API has already filtered — an `exec_only` event 404s, so there is
 * nothing here that needs to know about visibility.
 */
const MEMBER_AREAS = ["/events"];
const PRIVILEGED_AREAS = ["/exec", "/admin", "/events"];

function isPermitted(pathname: string, destination: string, privileged: boolean): boolean {
  if (pathname === destination) return true;
  // Sub-routes of the home destination: /portal/card, /exec/applications/123.
  if (pathname.startsWith(`${destination}/`)) return true;
  const areas = privileged ? PRIVILEGED_AREAS : MEMBER_AREAS;
  if (areas.some((area) => pathname === area || pathname.startsWith(`${area}/`))) {
    // A member with no membership has no business on the event list; the guard's own
    // routing already sends them to /apply or /status, and this keeps them there.
    return privileged || destination === "/portal";
  }
  // Reachable from anywhere: your own profile, and the privacy notice the form links to.
  return pathname.startsWith("/profile") || pathname.startsWith("/privacy");
}

export function RouteGuard({ children }: { children: React.ReactNode }) {
  const { session, loading } = useSession();
  const location = useLocation();
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);
  const [reloads, setReloads] = useState(0);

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
  }, [session, reloads]);

  if (loading) return <p>Loading…</p>;
  if (!session) return <Navigate to="/signin" replace state={{ from: location.pathname }} />;
  if (failed) return <p>Could not reach the portal. Try again shortly.</p>;
  if (!me) return <p>Loading…</p>;

  const destination = destinationFor(me);
  const privileged = me.roles.some((role) => PRIVILEGED.includes(role));
  if (!isPermitted(location.pathname, destination, privileged)) {
    return <Navigate to={destination} replace />;
  }

  const value: MeState = {
    me,
    readOnly: me.member_status === "expired" || me.member_status === "suspended",
    refresh: () => setReloads((count) => count + 1),
  };
  return <MeContext.Provider value={value}>{children}</MeContext.Provider>;
}
