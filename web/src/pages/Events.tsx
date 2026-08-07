/**
 * The member event list and detail (F-EVT-01, F-EVT-03, F-EVT-09).
 *
 * The detail page links to checkout once there are seats to sell. It deliberately gained
 * that link only when there was something behind it — a button that does nothing is worse
 * than no button, because it teaches a member the feature is broken.
 *
 * Two rules govern what is on screen:
 *
 * *Every price is rendered with its currency, and only in currencies the tier defines.*
 * A tier priced in CAD only shows one price. It does **not** show a THB figure, an
 * approximation, or a dash implying one is coming — there is no rate, and inventing a
 * display for one is how a rate gets requested (§6.2).
 *
 * *An `exec_only` event is simply absent.* The API returns 404 rather than 403, so there is
 * nothing here to hide: this component never learns such an event exists.
 */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, ApiError, formatMoney, newIdempotencyKey } from "../api/client";
import type { EventDetail, EventSummary, Tier } from "../api/client";

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

/** What a tier costs, per currency it accepts. Never a single figure, never a conversion. */
function TierPrices({ tier }: { tier: Tier }) {
  if (tier.prices.length === 0) return <span>Price to be confirmed</span>;
  return (
    <>
      {tier.prices.map((price, index) => (
        <span key={price.currency}>
          {index > 0 ? " · " : ""}
          {formatMoney(price)}
        </span>
      ))}
    </>
  );
}

export function Events() {
  const [rows, setRows] = useState<EventSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .events()
      .then((next) => !cancelled && setRows(next))
      .catch((caught) => !cancelled && setError((caught as ApiError).message));
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <main>
      <h1>Events</h1>
      {error && <p role="alert">{error}</p>}
      {rows === null && !error && <p>Loading…</p>}
      {rows !== null && rows.length === 0 && <p>No events are open at the moment.</p>}

      {rows !== null && rows.length > 0 && (
        <table>
          <caption>
            {rows.length} upcoming event{rows.length === 1 ? "" : "s"}
          </caption>
          <thead>
            <tr>
              <th scope="col">Event</th>
              <th scope="col">When</th>
              <th scope="col">Where</th>
              <th scope="col">Seats</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <Link to={`/events/${row.id}`}>{row.title_en}</Link>
                  {row.title_th && <div>{row.title_th}</div>}
                  {/* The state is in the words, not in a colour. */}
                  {row.status === "cancelled" && <div>Cancelled</div>}
                </td>
                <td>{formatDateTime(row.starts_at)}</td>
                <td>{row.venue ?? "—"}</td>
                <td>
                  {row.seats_remaining > 0
                    ? `${row.seats_remaining} of ${row.capacity} left`
                    : row.waitlist_enabled
                      ? "Full — waitlist open"
                      : "Full"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}

export function EventDetailPage() {
  const { eventId } = useParams<{ eventId: string }>();
  const [event, setEvent] = useState<EventDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!eventId) return;
    let cancelled = false;
    api
      .event(eventId)
      .then((next) => !cancelled && setEvent(next))
      // A 404 here is the honest answer for an event this member may not see (F-EVT-09).
      .catch((caught) => !cancelled && setError((caught as ApiError).message));
    return () => {
      cancelled = true;
    };
  }, [eventId]);

  async function joinWaitlist() {
    if (!eventId) return;
    setBusy(true);
    setError(null);
    try {
      // One key for this operation, reused if it has to be retried (NFR-REL-01).
      await api.joinWaitlist(eventId, newIdempotencyKey());
      setNotice("You are on the waitlist. We will email you if a seat comes free.");
      setEvent(await api.event(eventId));
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <main><p role="alert">{error}</p></main>;
  if (!event) return <main><p>Loading…</p></main>;

  return (
    <main>
      <h1>{event.title_en}</h1>
      {event.title_th && <p>{event.title_th}</p>}

      {event.status === "cancelled" && (
        <p role="alert">
          This event has been cancelled
          {event.cancellation_reason ? `: ${event.cancellation_reason}` : "."} Any tickets
          are no longer valid, and the finance team will be in touch about refunds.
        </p>
      )}
      {notice && <p role="status">{notice}</p>}

      <dl>
        <dt>When</dt>
        <dd>
          {formatDateTime(event.starts_at)} — {formatDateTime(event.ends_at)}
        </dd>
        <dt>Where</dt>
        <dd>{event.venue ?? "To be confirmed"}</dd>
        <dt>Seats</dt>
        <dd>
          {event.seats_remaining} of {event.capacity} remaining
        </dd>
        {event.points_earn > 0 && (
          <>
            <dt>Points</dt>
            <dd>{event.points_earn} for checking in</dd>
          </>
        )}
      </dl>

      {event.description_en && <p>{event.description_en}</p>}

      <h2>Tickets</h2>
      {/* F-EVT-07: one tier hides the selector. The prices still need showing. */}
      <table>
        <caption>
          Prices are shown in each currency the tier accepts. You choose your currency when
          you register.
        </caption>
        <thead>
          <tr>
            <th scope="col">Tier</th>
            <th scope="col">Price</th>
          </tr>
        </thead>
        <tbody>
          {event.tiers.map((tier) => (
            <tr key={tier.id}>
              <th scope="row">{tier.name}</th>
              <td>
                <TierPrices tier={tier} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {/* Chunk 4 gives this button somewhere to go. Registration is gated server-side on
          the buyer's role and membership (F-EVT-09); this only decides what to show. */}
      {event.status === "published" && event.seats_remaining > 0 && (
        <p>
          <Link to={`/events/${event.id}/checkout`}>Register for this event</Link>
        </p>
      )}

      {event.status === "published" &&
        event.seats_remaining === 0 &&
        event.waitlist_enabled && (
          <p>
            <button type="button" onClick={joinWaitlist} disabled={busy}>
              Join the waitlist
            </button>
          </p>
        )}
    </main>
  );
}