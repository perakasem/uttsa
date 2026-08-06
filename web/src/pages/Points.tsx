/**
 * The points ledger (F-MEM-01, F-PTS-01).
 *
 * Read-only, and it always will be from here: the ledger is append-only and every entry is
 * written by an event elsewhere — check-in, redemption, an exec adjustment. The balance
 * shown is the cached one on the member row; the entries are the truth behind it.
 */
import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { PointsEntry } from "../api/client";

export function Points() {
  const [ledger, setLedger] = useState<{ balance: number; entries: PointsEntry[] } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .points()
      .then((next) => !cancelled && setLedger(next))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, []);

  if (failed) return <p>Could not load your points. Try again shortly.</p>;
  if (!ledger) return <p>Loading…</p>;

  return (
    <section aria-labelledby="points-heading">
      <h2 id="points-heading">Points</h2>
      <p>Balance: {ledger.balance}</p>

      {ledger.entries.length === 0 ? (
        <p>No points activity yet. You earn points by checking in at events.</p>
      ) : (
        <table>
          <caption>Every entry, newest first</caption>
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">Type</th>
              <th scope="col">Amount</th>
              <th scope="col">Reason</th>
              <th scope="col">Balance after</th>
            </tr>
          </thead>
          <tbody>
            {ledger.entries.map((entry) => (
              <tr key={entry.id}>
                <td>{new Date(entry.created_at).toLocaleDateString()}</td>
                <td>{entry.type}</td>
                {/* The sign is in the number, not in a colour (NFR-A11Y-01). */}
                <td>{entry.amount > 0 ? `+${entry.amount}` : entry.amount}</td>
                <td>{entry.reason}</td>
                <td>{entry.balance_after}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
