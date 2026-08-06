/**
 * The exec review queue (F-APP-04, F-APP-05, F-APP-06, F-APP-08).
 *
 * This screen is the only membership gate, so two things are deliberate:
 *
 * A prior rejection is rendered as **advice, not a barrier** (F-APP-08). The row stays
 * selectable and approvable — the exec is told what happened before and decides. A previous
 * exec's "no" is information, not a policy.
 *
 * Batch approve mints one idempotency key for the batch and reuses it if the request has to
 * be retried. The server runs each application in its own savepoint and reports per-item
 * outcomes, so a row somebody else already decided reports a conflict without taking the
 * other nineteen down with it.
 */
import { useCallback, useEffect, useState } from "react";

import { api, ApiError, newIdempotencyKey } from "../../api/client";
import type { ApplicationView } from "../../api/client";

type StatusFilter = "pending" | "approved" | "rejected" | "all";
type Order = "asc" | "desc";

function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString();
}

export function ApplicationQueue() {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("pending");
  const [order, setOrder] = useState<Order>("asc");
  const [rows, setRows] = useState<ApplicationView[] | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState<ApplicationView | null>(null);

  const load = useCallback(() => {
    setRows(null);
    api
      .reviewQueue(statusFilter === "all" ? undefined : statusFilter, order)
      .then((next) => {
        setRows(next);
        setSelected(new Set());
        setError(null);
      })
      .catch((caught) => setError((caught as ApiError).message));
  }, [statusFilter, order]);

  useEffect(load, [load]);

  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll(pending: ApplicationView[]) {
    setSelected((current) =>
      current.size === pending.length ? new Set() : new Set(pending.map((row) => row.id)),
    );
  }

  async function approveSelected() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      // One key for this batch, reused on retry — see the module docstring.
      const { results } = await api.approveBatch([...selected], newIdempotencyKey());
      const approved = results.filter((result) => result.ok);
      const refused = results.filter((result) => !result.ok);
      setNotice(
        refused.length === 0
          ? `Approved ${approved.length}.`
          : `Approved ${approved.length}. ${refused.length} could not be approved: ` +
            refused.map((result) => result.error ?? "unknown reason").join("; "),
      );
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  async function approveOne(row: ApplicationView) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const { membership_id } = await api.approve(row.id, newIdempotencyKey());
      setNotice(`Approved ${row.name_en} — membership ${membership_id}.`);
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitRejection(row: ApplicationView, reason: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.reject(row.id, reason, newIdempotencyKey());
      setRejecting(null);
      setNotice(`Rejected ${row.name_en}. They have been emailed the reason.`);
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  const pending = (rows ?? []).filter((row) => row.status === "pending");

  return (
    <main>
      <h1>Applications</h1>

      <form aria-label="Filter the queue" onSubmit={(event) => event.preventDefault()}>
        <p>
          <label htmlFor="status-filter">Status</label>
          <select
            id="status-filter"
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as StatusFilter)}
          >
            <option value="pending">Pending</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="all">All</option>
          </select>

          <label htmlFor="order">Submitted</label>
          <select
            id="order"
            value={order}
            onChange={(event) => setOrder(event.target.value as Order)}
          >
            <option value="asc">Oldest first</option>
            <option value="desc">Newest first</option>
          </select>
        </p>
      </form>

      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      {pending.length > 0 && (
        <p>
          <button type="button" onClick={() => toggleAll(pending)}>
            {selected.size === pending.length ? "Clear selection" : "Select all pending"}
          </button>{" "}
          <button
            type="button"
            onClick={approveSelected}
            disabled={busy || selected.size === 0}
          >
            Approve {selected.size} selected
          </button>
        </p>
      )}

      {rows === null && <p>Loading…</p>}
      {rows !== null && rows.length === 0 && <p>Nothing in this view.</p>}

      {rows !== null && rows.length > 0 && (
        <table>
          <caption>
            {rows.length} application{rows.length === 1 ? "" : "s"}
          </caption>
          <thead>
            <tr>
              <th scope="col">
                <span className="visually-hidden">Select</span>
              </th>
              <th scope="col">Name</th>
              <th scope="col">Email</th>
              <th scope="col">University</th>
              <th scope="col">Program / year</th>
              <th scope="col">Submitted</th>
              <th scope="col">Status</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  {row.status === "pending" && (
                    <>
                      <input
                        id={`select-${row.id}`}
                        type="checkbox"
                        checked={selected.has(row.id)}
                        onChange={() => toggle(row.id)}
                      />
                      <label htmlFor={`select-${row.id}`} className="visually-hidden">
                        Select {row.name_en}
                      </label>
                    </>
                  )}
                </td>
                <td>
                  {row.name_en}
                  {row.name_th && <div>{row.name_th}</div>}
                  {row.prior_rejection && (
                    // Advisory (F-APP-08). It does not disable anything on this row.
                    <p role="note">
                      Heads up: an application from this address was rejected on{" "}
                      {formatDate(row.prior_rejection.decided_at)}
                      {row.prior_rejection.reason
                        ? ` — “${row.prior_rejection.reason}”`
                        : ""}
                      . You may still approve.
                    </p>
                  )}
                </td>
                <td>{row.email}</td>
                <td>{row.university ?? "—"}</td>
                <td>
                  {row.program ?? "—"}
                  {row.year !== null ? ` · year ${row.year}` : ""}
                </td>
                <td>{formatDate(row.submitted_at)}</td>
                <td>
                  {/* The state is in the words, not in a colour (NFR-A11Y-01). */}
                  {row.status}
                  {row.status === "rejected" && row.review_note && (
                    <div>Reason: {row.review_note}</div>
                  )}
                </td>
                <td>
                  {row.status === "pending" ? (
                    <>
                      <button type="button" disabled={busy} onClick={() => approveOne(row)}>
                        Approve
                      </button>{" "}
                      <button type="button" disabled={busy} onClick={() => setRejecting(row)}>
                        Reject…
                      </button>
                    </>
                  ) : (
                    <span>Decided {row.decided_at ? formatDate(row.decided_at) : ""}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {rejecting && (
        <RejectDialog
          application={rejecting}
          busy={busy}
          onCancel={() => setRejecting(null)}
          onSubmit={(reason) => submitRejection(rejecting, reason)}
        />
      )}
    </main>
  );
}

/**
 * The reason is required, because it is not for us — it goes to the applicant verbatim, in
 * the rejection email and on their status page (F-APP-06).
 */
function RejectDialog({
  application,
  busy,
  onCancel,
  onSubmit,
}: {
  application: ApplicationView;
  busy: boolean;
  onCancel: () => void;
  onSubmit: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");

  return (
    <section role="dialog" aria-modal="true" aria-labelledby="reject-heading">
      <h2 id="reject-heading">Reject {application.name_en}</h2>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit(reason.trim());
        }}
      >
        <p>
          <label htmlFor="reason">Reason</label>
          <textarea
            id="reason"
            required
            rows={4}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            aria-describedby="reason-note"
          />
          <span id="reason-note">
            Sent to the applicant word for word, so write it to be read by them.
          </span>
        </p>
        <button type="submit" disabled={busy || reason.trim().length === 0}>
          Reject
        </button>{" "}
        <button type="button" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </form>
    </section>
  );
}
