/**
 * The buyer's orders, inside the portal (F-PAY-04, F-GST-07).
 *
 * Two pages: a list, and one order with its reference code and payment instructions. They
 * live under `/portal` deliberately — the route guard already permits sub-routes of a
 * member's home destination, so nesting here needs no new permitted area and no change to
 * the guard at all.
 *
 * The order page is where a member goes to find out what to pay and how, so the reference
 * code is the most prominent thing on it: it is the join key a finance officer searches the
 * bank by, and an order paid without it is an order nobody can match.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, ApiError, formatMoney, newIdempotencyKey } from "../api/client";
import type { Order, OrderTicket } from "../api/client";

const STATUS_TEXT: Record<Order["status"], string> = {
  awaiting_payment: "Awaiting payment",
  pending_verification: "Payment being checked",
  payment_confirmed: "Payment confirmed",
  issued: "Tickets issued",
  checked_in: "Checked in",
  cancelled: "Cancelled",
  voided: "Voided",
  expired: "Expired — seats released",
  rejected: "Payment not accepted",
};

function holderText(ticket: OrderTicket): string {
  if (ticket.kind === "bearer") return "Spare pass — hand it to whoever comes";
  if (ticket.kind === "linked") return `${ticket.holder_name ?? ticket.holder_email} (member)`;
  return `${ticket.holder_name ?? "Guest"} — emailed to them`;
}

export function Orders() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .myOrders()
      .then((next) => !cancelled && setOrders(next))
      .catch((caught) => !cancelled && setError((caught as ApiError).message));
    return () => {
      cancelled = true;
    };
  }, []);

  if (error) return <p role="alert">{error}</p>;
  if (!orders) return <p>Loading…</p>;
  if (orders.length === 0) {
    return (
      <section aria-labelledby="orders">
        <h2 id="orders">Your orders</h2>
        <p>
          You have not registered for anything yet. <Link to="/events">See what is on</Link>.
        </p>
      </section>
    );
  }

  return (
    <section aria-labelledby="orders">
      <h2 id="orders">Your orders</h2>
      <table>
        <caption>Everything you have registered for</caption>
        <thead>
          <tr>
            <th scope="col">Event</th>
            <th scope="col">Reference</th>
            <th scope="col">Tickets</th>
            <th scope="col">Total</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          {orders.map((order) => (
            <tr key={order.id}>
              <td>
                <Link to={`/portal/orders/${order.id}`}>{order.event_title}</Link>
              </td>
              <td>{order.reference_code}</td>
              <td>{order.ticket_count}</td>
              {/* Never a bare number: the currency is what makes the figure mean
                  something, and the two differ by two orders of magnitude (§6.2). */}
              <td>{formatMoney(order.amount_due)}</td>
              <td>{STATUS_TEXT[order.status]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

export function OrderPage() {
  const { orderId } = useParams<{ orderId: string }>();
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [proofFile, setProofFile] = useState<File | null>(null);
  // An object already in the bucket, and the key that submits it. Survives a failed submit
  // so a retry re-sends the same claim instead of uploading the file a second time.
  const pendingProof = useRef<{ objectKey: string; key: string } | null>(null);

  const load = useCallback(() => {
    if (!orderId) return;
    api
      .order(orderId)
      .then((next) => {
        setOrder(next);
        setError(null);
      })
      .catch((caught) => setError((caught as ApiError).message));
  }, [orderId]);

  useEffect(load, [load]);

  /**
   * The three-step proof flow (F-PAY-11).
   *
   * The bytes never touch the API: the browser asks for a short-lived upload URL scoped to
   * one object key, PUTs the file straight to the private bucket, and only then tells the
   * API which key to look at. The PUT is a bare `fetch` on purpose — it addresses Supabase
   * Storage, not FastAPI, and must carry no bearer token of ours.
   *
   * Each key names a *logical operation* and is reused across that operation's retries
   * (NFR-REL-01). The submit key is minted once the object exists, because "submit this
   * object" is what is being retried — a key minted per click would replay the previous
   * refusal at a member who has since chosen a different file.
   */
  async function uploadProof(id: string, file: File) {
    if (!pendingProof.current) {
      const target = await api.proofUploadTarget(id, file.name, newIdempotencyKey());
      const put = await fetch(target.upload_url, {
        method: "PUT",
        body: file,
        headers: { "content-type": file.type },
      });
      if (!put.ok) {
        throw new Error("The upload did not finish. Check your connection and try again.");
      }
      pendingProof.current = { objectKey: target.object_key, key: newIdempotencyKey() };
    }
    await api.submitProof(id, pendingProof.current.objectKey, pendingProof.current.key);
    pendingProof.current = null;
    setProofFile(null);
  }

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  if (error && !order) return <p role="alert">{error}</p>;
  if (!order) return <p>Loading…</p>;

  const awaitingPayment = order.status === "awaiting_payment";
  const cancellable = awaitingPayment || order.status === "pending_verification";

  return (
    <section aria-labelledby="order">
      <h2 id="order">{order.event_title}</h2>
      <p>
        <Link to="/portal/orders">Back to your orders</Link>
      </p>

      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}

      <dl>
        <dt>Reference code</dt>
        <dd>{order.reference_code}</dd>
        <dt>Status</dt>
        <dd>{STATUS_TEXT[order.status]}</dd>
        <dt>Tickets</dt>
        <dd>{order.ticket_count}</dd>
        <dt>Total</dt>
        <dd>{formatMoney(order.amount_due)}</dd>
        {order.points_applied > 0 && (
          <>
            <dt>Points</dt>
            <dd>
              {order.points_applied} points, worth {formatMoney(order.discount)}. They come off
              your balance when a finance officer confirms the payment, not before.
            </dd>
          </>
        )}
        {order.hold_expires_at && (
          <>
            <dt>Seats held until</dt>
            <dd>{new Date(order.hold_expires_at).toLocaleString()}</dd>
          </>
        )}
      </dl>

      {awaitingPayment && (
        <section aria-labelledby="pay">
          <h3 id="pay">How to pay</h3>
          {order.payment_instructions ? (
            <p>{order.payment_instructions}</p>
          ) : (
            <p role="alert">
              We have not set up {order.currency} payment details yet. An exec will be in
              touch — your seats are held in the meantime.
            </p>
          )}
          <p role="note">
            Put <strong>{order.reference_code}</strong> in the message or memo field of the
            transfer. It is how we match your payment to this order.
          </p>
          <p>
            Once you have paid, upload a screenshot or receipt here. A finance officer checks
            it against the bank, and your tickets are emailed to each holder within 48 hours.
          </p>
          <p>
            <label htmlFor="proof">Payment screenshot or receipt</label>
            <input
              id="proof"
              type="file"
              accept="image/jpeg,image/png,image/webp,application/pdf"
              disabled={busy}
              onChange={(event) => {
                // A new file is a new upload, so the half-finished one is forgotten along
                // with the key that named it.
                pendingProof.current = null;
                setProofFile(event.target.files?.[0] ?? null);
              }}
            />
          </p>
          <button
            type="button"
            disabled={busy || !proofFile}
            onClick={() =>
              run(
                () => uploadProof(order.id, proofFile as File),
                "Thanks — a finance officer will check this against the bank.",
              )
            }
          >
            {busy ? "Sending…" : "I have paid"}
          </button>
        </section>
      )}

      {order.status === "pending_verification" && (
        <p role="status">
          A finance officer is checking your payment. Your seats are held until they do, and
          your tickets are emailed to each holder once it clears — within 48 hours.
        </p>
      )}

      <section aria-labelledby="holders">
        <h3 id="holders">Tickets on this order</h3>
        <table>
          <caption>Who each ticket is for</caption>
          <thead>
            <tr>
              <th scope="col">Holder</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {order.tickets.map((ticket) => (
              <tr key={ticket.id}>
                <td>{holderText(ticket)}</td>
                <td>{ticket.status === "pending" ? "Not issued yet" : ticket.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {cancellable && (
        <section aria-labelledby="cancel">
          <h3 id="cancel">Changed your mind?</h3>
          <p>
            Cancelling releases your seats and takes nothing from your points balance. If you
            used a discount code, you get that use back.
          </p>
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              run(
                () => api.cancelOrder(order.id, null, newIdempotencyKey()),
                "Your order is cancelled and the seats are back in the pool.",
              )
            }
          >
            {busy ? "Cancelling…" : "Cancel this order"}
          </button>
        </section>
      )}
    </section>
  );
}
