/**
 * The finance verification queue (F-PAY-05, F-PAY-06, F-PAY-11).
 *
 * Three things on this screen are load-bearing.
 *
 * **The rows are rendered in the order the server sent them.** F-PAY-06 sorts by event start
 * ascending — the event tomorrow outranks the order submitted first — and nothing here
 * re-sorts. A second ordering on the client is a second answer to "what should I work next",
 * and the officer would have no way to tell which one the digest email agreed with.
 *
 * **A proof URL is minted on click, never on load.** It lives for at most 60 seconds, so a
 * page that pre-fetched one per row would hand the officer thirty dead links. Each mint is
 * also an audited read of a member's bank screenshot (§10), and a page-load that audits
 * thirty reads nobody performed is worse than useless.
 *
 * **Batch confirm reports per order.** The server runs each in its own savepoint, so one
 * already-decided row must not take the other nineteen down with it — and the officer has to
 * be told exactly which of their clicks landed.
 */
import { useCallback, useEffect, useState } from "react";

import { api, ApiError, formatMoney, newIdempotencyKey } from "../../api/client";
import type { Currency, QueueFilters, VerificationEntry } from "../../api/client";

type Prompt = { row: VerificationEntry; kind: "reject" | "request-proof" };

const PROMPT_TEXT = {
  reject: {
    heading: "Reject",
    note: "Sent to the buyer word for word. Their seats are released and offered to the waitlist.",
    action: "Reject and release the seats",
  },
  "request-proof": {
    heading: "Ask for a better screenshot from",
    note: "Sent to the buyer word for word. Nothing about the order changes and the seats stay held.",
    action: "Request a new proof",
  },
} as const;

function whenText(iso: string): string {
  return new Date(iso).toLocaleString();
}

export function FinanceQueue() {
  const [filters, setFilters] = useState<QueueFilters>({});
  const [rows, setRows] = useState<VerificationEntry[] | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bankReference, setBankReference] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [prompt, setPrompt] = useState<Prompt | null>(null);

  const load = useCallback(() => {
    setRows(null);
    api
      .verificationQueue(filters)
      .then((next) => {
        setRows(next);
        setSelected(new Set());
        setError(null);
      })
      .catch((caught) => setError((caught as ApiError).message));
  }, [filters]);

  useEffect(load, [load]);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  function toggle(orderId: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(orderId)) next.delete(orderId);
      else next.add(orderId);
      return next;
    });
  }

  async function openProof(row: VerificationEntry) {
    setError(null);
    try {
      const { url } = await api.proofUrl(row.order_id);
      window.open(url, "_blank", "noopener");
    } catch (caught) {
      setError((caught as ApiError).message);
    }
  }

  const reference = bankReference.trim() || null;

  async function confirmOne(row: VerificationEntry) {
    await run(async () => {
      const decision = await api.confirmVerification(
        row.order_id,
        reference,
        newIdempotencyKey(),
      );
      return `Confirmed ${decision.reference_code}. ${decision.tickets_issued} ticket(s) issued and emailed.`;
    });
  }

  async function confirmSelected() {
    await run(async () => {
      // One key for this batch, reused on retry (NFR-REL-01).
      const { results } = await api.batchConfirm([...selected], reference, newIdempotencyKey());
      const landed = results.filter((result) => result.ok);
      const refused = results.filter((result) => !result.ok);
      if (refused.length === 0) return `Confirmed ${landed.length}.`;
      return (
        `Confirmed ${landed.length}. ${refused.length} could not be confirmed: ` +
        refused.map((result) => `${result.order_id} — ${result.error ?? "unknown"}`).join("; ")
      );
    });
  }

  async function submitPrompt(reason: string) {
    const { row, kind } = prompt as Prompt;
    await run(async () => {
      if (kind === "reject") {
        const decision = await api.rejectVerification(row.order_id, reason, newIdempotencyKey());
        setPrompt(null);
        return `Rejected ${decision.reference_code}. ${decision.seats_released} seat(s) released and the buyer told why.`;
      }
      const decision = await api.requestBetterProof(row.order_id, reason, newIdempotencyKey());
      setPrompt(null);
      return `Asked for a new proof on ${decision.reference_code}. The seats are still held.`;
    });
  }

  return (
    <main>
      <h1>Payment verification</h1>
      <p>
        Soonest event first. An order marked urgent is for an event starting within 48 hours —
        those members may reach the door before their ticket does.
      </p>

      <form aria-label="Filter the queue" onSubmit={(event) => event.preventDefault()}>
        <p>
          <label htmlFor="currency">Currency</label>
          <select
            id="currency"
            value={filters.currency ?? ""}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                currency: (event.target.value || undefined) as Currency | undefined,
              }))
            }
          >
            <option value="">Any</option>
            <option value="CAD">CAD</option>
            <option value="THB">THB</option>
          </select>

          <label htmlFor="urgent">Urgency</label>
          <select
            id="urgent"
            value={filters.urgent === undefined ? "" : String(filters.urgent)}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                urgent: event.target.value === "" ? undefined : event.target.value === "true",
              }))
            }
          >
            <option value="">Any</option>
            <option value="true">Urgent only</option>
            <option value="false">Not urgent</option>
          </select>

          <label htmlFor="min-age">Waiting at least (hours)</label>
          <input
            id="min-age"
            type="number"
            min={0}
            value={filters.min_age_hours ?? 0}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                min_age_hours: Number(event.target.value) || undefined,
              }))
            }
          />
        </p>
      </form>

      <p>
        <label htmlFor="bank-reference">Bank reference</label>
        <input
          id="bank-reference"
          type="text"
          value={bankReference}
          onChange={(event) => setBankReference(event.target.value)}
          aria-describedby="bank-reference-note"
        />
        <span id="bank-reference-note">
          Optional. Whatever identifies the statement line you matched — it is recorded with
          the confirmation, and applies to every order you confirm below.
        </span>
      </p>

      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      {rows !== null && rows.length > 0 && (
        <p>
          <button type="button" onClick={confirmSelected} disabled={busy || selected.size === 0}>
            Confirm {selected.size} selected
          </button>
        </p>
      )}

      {rows === null && <p>Loading…</p>}
      {rows !== null && rows.length === 0 && <p>Nothing is waiting on a decision.</p>}

      {rows !== null && rows.length > 0 && (
        <table>
          <caption>
            {rows.length} registration{rows.length === 1 ? "" : "s"} awaiting verification
          </caption>
          <thead>
            <tr>
              <th scope="col">
                <span className="visually-hidden">Select</span>
              </th>
              <th scope="col">Event</th>
              <th scope="col">Reference</th>
              <th scope="col">Buyer</th>
              <th scope="col">Holders</th>
              <th scope="col">Expected</th>
              <th scope="col">Waiting</th>
              <th scope="col">Proof</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.order_id}>
                <td>
                  <input
                    id={`select-${row.order_id}`}
                    type="checkbox"
                    checked={selected.has(row.order_id)}
                    onChange={() => toggle(row.order_id)}
                  />
                  <label htmlFor={`select-${row.order_id}`} className="visually-hidden">
                    Select {row.reference_code}
                  </label>
                </td>
                <td>
                  {row.event_title}
                  <div>{whenText(row.starts_at)}</div>
                  {/* Urgency is in the words, not in a colour (NFR-A11Y-01). */}
                  {row.urgent && <div>Urgent — starts within 48 hours</div>}
                </td>
                <td>{row.reference_code}</td>
                <td>
                  {row.buyer_name}
                  <div>{row.buyer_email}</div>
                </td>
                <td>
                  <ul>
                    {row.holders.map((holder) => (
                      <li key={holder.ticket_id}>
                        {holder.name ?? "Bearer pass"}
                        {holder.email ? ` — ${holder.email}` : ""}
                        {holder.linked ? " (member)" : ""}
                      </li>
                    ))}
                  </ul>
                </td>
                <td>
                  {/* Never a bare number: CAD and THB are never comparable (§6.2). */}
                  {formatMoney(row.amount_due)}
                  {row.points_applied > 0 && <div>{row.points_applied} points applied</div>}
                </td>
                <td>
                  {row.waiting_hours}h
                  {row.submitted_at && <div>Since {whenText(row.submitted_at)}</div>}
                </td>
                <td>
                  {row.has_proof ? (
                    <button type="button" onClick={() => openProof(row)}>
                      View proof
                    </button>
                  ) : (
                    <span>None uploaded</span>
                  )}
                </td>
                <td>
                  <button type="button" disabled={busy} onClick={() => confirmOne(row)}>
                    Confirm
                  </button>{" "}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setPrompt({ row, kind: "reject" })}
                  >
                    Reject…
                  </button>{" "}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setPrompt({ row, kind: "request-proof" })}
                  >
                    Ask for a better proof…
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {prompt && (
        <ReasonDialog
          prompt={prompt}
          busy={busy}
          onCancel={() => setPrompt(null)}
          onSubmit={submitPrompt}
        />
      )}
    </main>
  );
}

/**
 * The reason is required and goes to the buyer verbatim.
 *
 * A member told only "rejected" cannot tell a mistyped reference code from a transfer that
 * never left their bank, and the same text is the only thing that tells someone asked for a
 * new screenshot what was wrong with the first one.
 */
function ReasonDialog({
  prompt,
  busy,
  onCancel,
  onSubmit,
}: {
  prompt: Prompt;
  busy: boolean;
  onCancel: () => void;
  onSubmit: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  const text = PROMPT_TEXT[prompt.kind];

  return (
    <section role="dialog" aria-modal="true" aria-labelledby="reason-heading">
      <h2 id="reason-heading">
        {text.heading} {prompt.row.buyer_name} — {prompt.row.reference_code}
      </h2>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit(reason.trim());
        }}
      >
        <p>
          <label htmlFor="decision-reason">Reason</label>
          <textarea
            id="decision-reason"
            required
            rows={4}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            aria-describedby="decision-reason-note"
          />
          <span id="decision-reason-note">{text.note}</span>
        </p>
        <button type="submit" disabled={busy || reason.trim().length === 0}>
          {text.action}
        </button>{" "}
        <button type="button" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </form>
    </section>
  );
}
