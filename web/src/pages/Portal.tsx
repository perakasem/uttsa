/**
 * The member portal (F-MEM-01, F-MEM-05).
 *
 * Read-only when the term has lapsed — except renewal, which is the one thing a lapsed
 * member must still be able to do. The read-only flag comes from the route guard, which is
 * the only place the membership state from GET /me is read. This page deliberately names
 * none of those fields, in prose or in code: the guard test greps for them.
 */
import { useCallback, useEffect, useState } from "react";
import { Link, Route, Routes } from "react-router-dom";

import { api, ApiError, newIdempotencyKey } from "../api/client";
import type { Profile } from "../api/client";
import { useMe } from "../routing/RouteGuard";
import { MemberCard } from "./MemberCard";
import { OrderPage, Orders } from "./Orders";
import { Points } from "./Points";

export function Portal() {
  const { readOnly, refresh } = useMe();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [failed, setFailed] = useState(false);
  const [renewError, setRenewError] = useState<string | null>(null);
  const [renewing, setRenewing] = useState(false);

  const load = useCallback(() => {
    api
      .profile()
      .then(setProfile)
      .catch(() => setFailed(true));
  }, []);

  useEffect(load, [load]);

  async function renew() {
    setRenewing(true);
    setRenewError(null);
    try {
      // One key for this renewal: a double tap replays the first response rather than
      // extending the term twice.
      await api.renew(newIdempotencyKey());
      load();
      refresh();
    } catch (caught) {
      setRenewError((caught as ApiError).message);
    } finally {
      setRenewing(false);
    }
  }

  if (failed) return <p>Could not load your portal. Try again shortly.</p>;
  if (!profile) return <p>Loading…</p>;

  const membership = profile.membership;

  return (
    <main>
      <h1>Member portal</h1>
      {readOnly && (
        <p role="status">
          Your membership has lapsed, so the portal is read-only. Renewing below restores it.
        </p>
      )}

      <nav>
        <Link to="/portal">Card</Link> · <Link to="/portal/points">Points</Link> ·{" "}
        <Link to="/portal/orders">Orders</Link> · <Link to="/events">Events</Link> ·{" "}
        <Link to="/profile">Profile</Link>
      </nav>

      {!membership && <p>This account does not hold a membership.</p>}

      {membership && (
        <Routes>
          <Route
            path="/"
            element={
              <>
                <MemberCard membership={membership} />
                <section aria-labelledby="term">
                  <h2 id="term">Membership term</h2>
                  <p>
                    Expires {membership.term_expiry}
                    {membership.days_until_expiry >= 0
                      ? ` (${membership.days_until_expiry} days from now)`
                      : " — lapsed"}
                    .
                  </p>
                  <p>
                    Points balance: {membership.points_balance}.{" "}
                    <Link to="/portal/points">See the full ledger</Link>.
                  </p>
                  {membership.renewal_available ? (
                    <>
                      <button type="button" onClick={renew} disabled={renewing}>
                        {renewing ? "Renewing…" : "Renew membership"}
                      </button>
                      {/* F-MEM-05: no payment, no re-application, same membership ID. */}
                      <p>Free, keeps the same membership ID, and no re-application.</p>
                    </>
                  ) : (
                    <p>Renewal opens 30 days before your term ends.</p>
                  )}
                  {renewError && <p role="alert">{renewError}</p>}
                </section>
              </>
            }
          />
          <Route path="/points" element={<Points />} />
          <Route path="/orders" element={<Orders />} />
          <Route path="/orders/:orderId" element={<OrderPage />} />
        </Routes>
      )}
    </main>
  );
}
