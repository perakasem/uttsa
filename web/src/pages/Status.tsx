/**
 * Application status (F-APP-02a, F-APP-06).
 *
 * A rejection shows its reason verbatim — the exec wrote it and the email already carries
 * it, so hiding it here would only make the portal the least informative place to look.
 *
 * This page does not branch on the routing state from `GET /me`; it reads the decision from
 * `/applications/me`, which is a different question ("what happened") from the one the
 * route guard asks ("where do you belong"). The two statuses look alike and are not: the
 * guard test greps for the routing field names, so they are absent here on purpose.
 */
import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { ApplicationStatus } from "../api/client";

export function Status() {
  const [application, setApplication] = useState<ApplicationStatus | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .myApplication()
      .then((next) => !cancelled && setApplication(next))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, []);

  if (failed) return <p>Could not load your application. Try again shortly.</p>;
  if (!application) return <p>Loading…</p>;

  return (
    <main>
      <h1>Application status</h1>

      {application.status === "pending" && (
        <>
          <p>
            <strong>Pending review.</strong> Your application is with the exec team.
          </p>
          <p>
            Submitted {new Date(application.submitted_at).toLocaleDateString()}. We will email
            you when there is a decision.
          </p>
        </>
      )}

      {application.status === "rejected" && (
        <>
          <p>
            <strong>Not approved.</strong>
          </p>
          {application.reason && (
            <p>
              Reason given: <q>{application.reason}</q>
            </p>
          )}
          <p>
            If you think this was a mistake, reply to the email we sent and an exec will take
            another look.
          </p>
        </>
      )}

      {application.status === "approved" && (
        <p>
          <strong>Approved.</strong> Your membership is active — open the portal for your
          member card.
        </p>
      )}
    </main>
  );
}
