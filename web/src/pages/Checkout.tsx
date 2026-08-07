/**
 * Event checkout (F-PAY-01..03, F-GST, F-PRV-05).
 *
 * One page rather than a wizard: the whole thing is a tier, a count, and at most one
 * discount, and a member on a phone should see the total change as they touch it.
 *
 * **The client computes no money.** Every figure on screen comes from `POST
 * /events/{id}/quote`, which is re-requested whenever an input changes. There is no local
 * multiplication of a price by a quantity anywhere in this file — that number would be
 * right until the day it was not, and the day it was not would be a member arguing with a
 * finance officer.
 *
 * **Bearer is the default for every guest row.** A bearer ticket collects no third-party
 * data at all, and PRD §15 asks for it to be the surfaced path rather than a hidden one.
 * The name and email fields appear only when the buyer chooses to name someone, and the
 * permission affirmation appears only once that produces a non-member.
 */
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError, formatMoney, newIdempotencyKey } from "../api/client";
import type { Currency, EventDetail, HolderInput, Quote, Tier } from "../api/client";

/** A guest row as the form holds it. `named` is the bearer/named toggle. */
interface GuestRow {
  named: boolean;
  name: string;
  email: string;
}

const EMPTY_GUEST: GuestRow = { named: false, name: "", email: "" };

/** Which currencies this tier can actually be bought in (F-EVT-03). */
function currenciesFor(event: EventDetail, tier: Tier | undefined): Currency[] {
  if (!tier) return [];
  return event.accepted_currencies.filter(
    (currency) =>
      !tier.excluded_currencies.includes(currency) &&
      tier.prices.some((price) => price.currency === currency),
  );
}

function toHolderInput(guest: GuestRow): HolderInput {
  // A row the buyer left alone sends nothing at all, which is what makes it a bearer.
  return guest.named ? { name: guest.name, email: guest.email } : {};
}

export function Checkout() {
  const { eventId } = useParams<{ eventId: string }>();
  const navigate = useNavigate();

  const [event, setEvent] = useState<EventDetail | null>(null);
  const [tierId, setTierId] = useState<string>("");
  const [currency, setCurrency] = useState<Currency | "">("");
  const [guests, setGuests] = useState<GuestRow[]>([]);
  const [discountMode, setDiscountMode] = useState<"none" | "code" | "points">("none");
  const [code, setCode] = useState("");
  const [points, setPoints] = useState("");
  const [affirmed, setAffirmed] = useState(false);

  const [quote, setQuote] = useState<Quote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!eventId) return;
    let cancelled = false;
    api
      .event(eventId)
      .then((next) => {
        if (cancelled) return;
        setEvent(next);
        const first = [...next.tiers].sort((a, b) => a.sort_order - b.sort_order)[0];
        if (first) setTierId(first.id);
      })
      // A 404 is the honest answer for an event this member may not see (F-EVT-09).
      .catch((caught) => !cancelled && setError((caught as ApiError).message));
    return () => {
      cancelled = true;
    };
  }, [eventId]);

  const tier = event?.tiers.find((t) => t.id === tierId);
  const available = event && tier ? currenciesFor(event, tier) : [];

  // Settle on a currency the chosen tier actually has a price in. Changing tier can make
  // the current choice invalid, and a stale selection would ask for a price that is null.
  useEffect(() => {
    if (available.length === 0) return;
    if (!currency || !available.includes(currency)) setCurrency(available[0]);
  }, [available, currency]);

  const refreshQuote = useCallback(async () => {
    if (!eventId || !tierId || !currency) return;
    setQuoteError(null);
    try {
      const next = await api.quote(
        eventId,
        {
          tier_id: tierId,
          currency,
          guests: guests.map(toHolderInput),
          discount_code: discountMode === "code" && code.trim() ? code.trim() : null,
          points: discountMode === "points" ? Number(points) || 0 : 0,
        },
        // A quote is its own operation each time it is asked for, so it gets its own key.
        newIdempotencyKey(),
      );
      setQuote(next);
    } catch (caught) {
      setQuote(null);
      setQuoteError((caught as ApiError).message);
    }
  }, [eventId, tierId, currency, guests, discountMode, code, points]);

  // Debounced, because the discount-code and points fields would otherwise re-quote on
  // every keystroke — and each quote is a request that mints an idempotency key and writes
  // a row for it. Typing "SPRING25" should cost one quote, not eight.
  useEffect(() => {
    const timer = setTimeout(() => void refreshQuote(), 300);
    return () => clearTimeout(timer);
  }, [refreshQuote]);

  function updateGuest(index: number, patch: Partial<GuestRow>) {
    setGuests(guests.map((guest, i) => (i === index ? { ...guest, ...patch } : guest)));
  }

  async function submit(submitEvent: React.FormEvent) {
    submitEvent.preventDefault();
    if (!eventId || !tierId || !currency) return;
    setSubmitting(true);
    setError(null);
    try {
      // ONE key for this registration, reused if the request has to be retried. A fresh
      // key per attempt would let a retry take a second set of seats (NFR-REL-01).
      const created = await api.createOrder(
        eventId,
        {
          tier_id: tierId,
          currency,
          guests: guests.map(toHolderInput),
          discount_code: discountMode === "code" && code.trim() ? code.trim() : null,
          points: discountMode === "points" ? Number(points) || 0 : 0,
          permission_affirmed: affirmed,
        },
        newIdempotencyKey(),
      );
      navigate(`/portal/orders/${created.id}`);
    } catch (caught) {
      setError((caught as ApiError).message);
      setSubmitting(false);
    }
  }

  if (error && !event) return <main><p role="alert">{error}</p></main>;
  if (!event) return <main><p>Loading…</p></main>;

  const maxGuests = event.max_guests_per_order;
  const canAddGuest = guests.length < maxGuests;

  return (
    <main>
      <h1>Register for {event.title_en}</h1>
      <p>
        <Link to={`/events/${event.id}`}>Back to the event</Link>
      </p>

      {quote?.warnings.map((warning) => (
        <p role="note" key={warning}>
          {warning}
        </p>
      ))}

      <form onSubmit={submit}>
        <section aria-labelledby="ticket">
          <h2 id="ticket">Your ticket</h2>

          {/* F-EVT-07: one tier means no selector at all. */}
          {event.tiers.length > 1 && (
            <p>
              <label htmlFor="tier">Ticket type</label>
              <select id="tier" value={tierId} onChange={(e) => setTierId(e.target.value)}>
                {[...event.tiers]
                  .sort((a, b) => a.sort_order - b.sort_order)
                  .map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.name}
                    </option>
                  ))}
              </select>
            </p>
          )}

          {/* Decision D8: the member picks, and it is immutable once the order exists.
              Hidden when there is only one, because a selector with one option is noise. */}
          {available.length > 1 && (
            <p>
              <label htmlFor="currency">Pay in</label>
              <select
                id="currency"
                value={currency}
                onChange={(e) => setCurrency(e.target.value as Currency)}
              >
                {available.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
              <span>You cannot change this later — cancel and register again instead.</span>
            </p>
          )}
        </section>

        <section aria-labelledby="guests">
          <h2 id="guests">Bringing someone?</h2>
          <p>
            You can bring up to {maxGuests}. A spare pass carries no name and no email — you
            hand it to whoever comes. Naming someone lets us email them their own ticket, and
            if they are a member it earns them their own attendance points.
          </p>

          {guests.map((guest, index) => (
            <fieldset key={index}>
              <legend>Guest {index + 1}</legend>
              {/* Input as a direct child of the <p>: the stylesheet's checkbox row is
                  `form p:has(> input[type="checkbox"])`, which a wrapping label defeats. */}
              <p>
                <input
                  id={`named-${index}`}
                  type="checkbox"
                  checked={guest.named}
                  onChange={(e) => updateGuest(index, { named: e.target.checked })}
                />
                <label htmlFor={`named-${index}`}>
                  Name this guest and email them their ticket
                  <span>
                    Leave this unticked for a spare pass. We then hold no information about
                    them at all.
                  </span>
                </label>
              </p>
              {guest.named && (
                <>
                  <p>
                    <label htmlFor={`name-${index}`}>Their name</label>
                    <input
                      id={`name-${index}`}
                      value={guest.name}
                      required
                      onChange={(e) => updateGuest(index, { name: e.target.value })}
                    />
                    <span>Shown at the door when they arrive.</span>
                  </p>
                  <p>
                    <label htmlFor={`email-${index}`}>Their email</label>
                    <input
                      id={`email-${index}`}
                      type="email"
                      value={guest.email}
                      required
                      onChange={(e) => updateGuest(index, { email: e.target.value })}
                    />
                  </p>
                </>
              )}
              <button
                type="button"
                onClick={() => setGuests(guests.filter((_, i) => i !== index))}
              >
                Remove guest {index + 1}
              </button>
            </fieldset>
          ))}

          {canAddGuest && (
            <button type="button" onClick={() => setGuests([...guests, { ...EMPTY_GUEST }])}>
              Add a guest
            </button>
          )}
        </section>

        <section aria-labelledby="discount">
          <h2 id="discount">Discount</h2>
          {/* D6: points and codes never stack, so the UI is an either/or rather than two
              fields that can both be filled in and then rejected. */}
          <p>
            <input
              id="discount-none"
              type="radio"
              name="discount"
              checked={discountMode === "none"}
              onChange={() => setDiscountMode("none")}
            />
            <label htmlFor="discount-none">No discount</label>
          </p>
          <p>
            <input
              id="discount-code"
              type="radio"
              name="discount"
              checked={discountMode === "code"}
              onChange={() => setDiscountMode("code")}
            />
            <label htmlFor="discount-code">Use a discount code</label>
          </p>
          {discountMode === "code" && (
            <p>
              <label htmlFor="code">Discount code</label>
              <input id="code" value={code} onChange={(e) => setCode(e.target.value)} />
            </p>
          )}
          <p>
            <input
              id="discount-points"
              type="radio"
              name="discount"
              checked={discountMode === "points"}
              onChange={() => setDiscountMode("points")}
            />
            <label htmlFor="discount-points">Spend points</label>
          </p>
          {discountMode === "points" && (
            <p>
              <label htmlFor="points">Points to spend</label>
              <input
                id="points"
                type="number"
                min={0}
                value={points}
                onChange={(e) => setPoints(e.target.value)}
              />
              {quote?.points_cap && (
                <span>
                  Points can cover at most {formatMoney(quote.points_cap)} of this order.
                  Anything above that is not spent.
                </span>
              )}
            </p>
          )}
        </section>

        <section aria-labelledby="summary">
          <h2 id="summary">What you will pay</h2>
          {quoteError && <p role="alert">{quoteError}</p>}
          {quote && (
            <>
              <table>
                <caption>
                  {quote.ticket_count} ticket{quote.ticket_count === 1 ? "" : "s"}
                </caption>
                <tbody>
                  <tr>
                    <th scope="row">Tickets</th>
                    <td>{formatMoney(quote.gross)}</td>
                  </tr>
                  {quote.discount.minor > 0 && (
                    <tr>
                      <th scope="row">
                        {quote.discount_code
                          ? `Code ${quote.discount_code}`
                          : `${quote.points_applied} points`}
                      </th>
                      <td>−{formatMoney(quote.discount)}</td>
                    </tr>
                  )}
                  <tr>
                    <th scope="row">Total</th>
                    <td>{formatMoney(quote.amount_due)}</td>
                  </tr>
                </tbody>
              </table>

              <table>
                <caption>Who these tickets are for</caption>
                <thead>
                  <tr>
                    <th scope="col">Holder</th>
                    <th scope="col">Kind</th>
                    <th scope="col">Earns points</th>
                  </tr>
                </thead>
                <tbody>
                  {quote.holders.map((holder, index) => (
                    <tr key={index}>
                      <td>{holder.label}</td>
                      <td>
                        {holder.kind === "bearer"
                          ? "Spare pass"
                          : holder.kind === "linked"
                            ? "Member"
                            : "Guest"}
                      </td>
                      {/* F-GST-04, stated before the money moves: buying ten tickets
                          earns one person's worth of points, whoever holds them. */}
                      <td>{holder.earns_points ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {quote.permission_required && (
                <>
                  <p role="note">
                    You have named a guest who is not a member. We will hold their name and
                    email so we can send them their ticket, and we delete both 90 days after
                    the event. If you would rather share nothing about them, untick “name
                    this guest” and hand them a spare pass instead.
                  </p>
                  <p>
                    <input
                      id="affirm"
                      type="checkbox"
                      checked={affirmed}
                      onChange={(e) => setAffirmed(e.target.checked)}
                    />
                    <label htmlFor="affirm">
                      I have their permission to share their name and email with UTTSA
                    </label>
                  </p>
                </>
              )}

              {quote.amount_due.minor === 0 ? (
                <p role="status">
                  There is nothing to pay. Your tickets are confirmed as soon as you
                  register.
                </p>
              ) : (
                <p>
                  After registering you will get payment instructions and a reference code.
                  Your seats are held for 24 hours while you pay.
                </p>
              )}
            </>
          )}

          {error && <p role="alert">{error}</p>}

          <button
            type="submit"
            disabled={
              submitting ||
              !quote ||
              (quote.permission_required && !affirmed)
            }
          >
            {submitting ? "Registering…" : "Register"}
          </button>
        </section>
      </form>
    </main>
  );
}
