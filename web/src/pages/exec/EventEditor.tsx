/**
 * The event editor, and the price matrix (F-EVT-02, F-EVT-03, F-EVT-10, F-EVT-11).
 *
 * The matrix is the reason this screen exists, and its shape is the requirement: **tiers
 * down, accepted currencies across, one hand-entered cell each.** There is no "copy from
 * CAD", no computed column, and no placeholder implying a THB price could be derived from a
 * CAD one — every affordance of that kind is a request for a cross-currency rate, and there
 * is none (§6.2).
 *
 * A tier that does not accept a currency says so with the **excluded** checkbox. That is a
 * different state from an empty cell, and keeping them distinct is what makes the publish
 * check decidable: empty means unfinished, excluded means finished and deliberate.
 *
 * Publish is disabled while `publish_blockers` is non-empty, and the list is on screen the
 * whole time. An exec should never have to click publish to find out what is missing.
 */
import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { api, ApiError, newIdempotencyKey } from "../../api/client";
import type { Currency, EventDetail, PointValueView, Tier } from "../../api/client";

const ALL_CURRENCIES: Currency[] = ["CAD", "THB"];

/** The amount a tier defines in one currency, or null if it defines none. */
function priceIn(tier: Tier, currency: Currency): number | null {
  return tier.prices.find((price) => price.currency === currency)?.minor ?? null;
}

export function EventEditor() {
  const { eventId } = useParams<{ eventId: string }>();
  const [event, setEvent] = useState<EventDetail | null>(null);
  const [pointValues, setPointValues] = useState<PointValueView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    if (!eventId) return;
    api
      .event(eventId)
      .then((next) => {
        setEvent(next);
        setError(null);
      })
      .catch((caught) => setError((caught as ApiError).message));
  }, [eventId]);

  useEffect(load, [load]);

  useEffect(() => {
    // Admin-only, so an exec gets a 403 here. That is fine: the blocker list from the
    // server already explains a missing point_value; this only enriches the hint.
    api
      .pointValues()
      .then(setPointValues)
      .catch(() => setPointValues(null));
  }, []);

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

  if (error && !event) return <main><p role="alert">{error}</p></main>;
  if (!event) return <main><p>Loading…</p></main>;

  const configured = pointValues?.map((value) => value.currency) ?? null;
  const canPublish = event.status === "draft" && event.publish_blockers.length === 0;

  return (
    <main>
      <h1>{event.title_en}</h1>
      <p>Status: {event.status}</p>

      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      <h2>Currencies</h2>
      <p role="note">
        Each currency is priced by hand, per tier. Nothing is converted between them, and a
        price in one says nothing about the other.
      </p>
      <form aria-label="Accepted currencies" onSubmit={(e) => e.preventDefault()}>
        {ALL_CURRENCIES.map((currency) => {
          const accepted = event.accepted_currencies.includes(currency);
          // F-EVT-11: a currency with no configured point value cannot be published, so
          // say why here rather than at the publish click.
          const unconfigured = configured !== null && !configured.includes(currency);
          return (
            <p key={currency}>
              <input
                id={`accept-${currency}`}
                type="checkbox"
                checked={accepted}
                disabled={busy || event.status === "cancelled"}
                onChange={() =>
                  run(
                    () =>
                      api.updateEvent(
                        event.id,
                        {
                          accepted_currencies: accepted
                            ? event.accepted_currencies.filter((c) => c !== currency)
                            : [...event.accepted_currencies, currency],
                        },
                        newIdempotencyKey(),
                      ),
                    `${currency} ${accepted ? "no longer" : "now"} accepted.`,
                  )
                }
              />
              <label htmlFor={`accept-${currency}`}>Accept {currency}</label>
              {unconfigured && (
                <span role="note">
                  point_value[{currency}] is not configured — an admin must set it before
                  this event can be published.
                </span>
              )}
            </p>
          );
        })}
      </form>

      <h2>Price matrix</h2>
      <PriceMatrix
        event={event}
        busy={busy}
        onSetPrice={(tierId, currency, minor) =>
          run(
            () => api.setTierPrice(tierId, currency, minor, newIdempotencyKey()),
            `${currency} price saved.`,
          )
        }
        onClearPrice={(tierId, currency) =>
          run(
            () => api.clearTierPrice(tierId, currency, newIdempotencyKey()),
            `${currency} price removed.`,
          )
        }
        onToggleExcluded={(tier, currency) =>
          run(
            () =>
              api.updateTier(
                tier.id,
                {
                  excluded_currencies: tier.excluded_currencies.includes(currency)
                    ? tier.excluded_currencies.filter((c) => c !== currency)
                    : [...tier.excluded_currencies, currency],
                },
                newIdempotencyKey(),
              ),
            `${tier.name} updated.`,
          )
        }
      />

      <AddTier
        busy={busy}
        onAdd={(name) =>
          run(
            () => api.createTier(event.id, { name }, newIdempotencyKey()),
            `Added tier ${name}.`,
          )
        }
      />

      <h2>Publishing</h2>
      {event.publish_blockers.length > 0 ? (
        <div role="alert">
          <p>This event cannot be published yet:</p>
          <ul>
            {event.publish_blockers.map((blocker) => (
              <li key={blocker}>{blocker}</li>
            ))}
          </ul>
        </div>
      ) : (
        event.status === "draft" && <p role="status">Ready to publish.</p>
      )}

      <p>
        <button
          type="button"
          disabled={busy || !canPublish}
          onClick={() =>
            run(
              () => api.publishEvent(event.id, newIdempotencyKey()),
              "Published. Members can see it now.",
            )
          }
        >
          Publish
        </button>{" "}
        {(event.status === "published" || event.status === "closed") && (
          <CancelEvent
            busy={busy}
            onCancel={(reason) =>
              run(
                () => api.cancelEvent(event.id, reason || null, newIdempotencyKey()),
                "Cancelled. Every ticket holder has been emailed.",
              )
            }
          />
        )}
      </p>
    </main>
  );
}

function PriceMatrix({
  event,
  busy,
  onSetPrice,
  onClearPrice,
  onToggleExcluded,
}: {
  event: EventDetail;
  busy: boolean;
  onSetPrice: (tierId: string, currency: Currency, minor: number) => void;
  onClearPrice: (tierId: string, currency: Currency) => void;
  onToggleExcluded: (tier: Tier, currency: Currency) => void;
}) {
  if (event.tiers.length === 0) {
    return <p>No tiers yet. Add one below — an event needs at least one to be published.</p>;
  }

  return (
    <table>
      <caption>
        One cell per tier and currency. Amounts are in minor units: cents for CAD, satang for
        THB. Leave a cell empty only if you still intend to price it — if the tier does not
        accept that currency, mark it excluded instead.
      </caption>
      <thead>
        <tr>
          <th scope="col">Tier</th>
          {event.accepted_currencies.map((currency) => (
            <th key={currency} scope="col">
              {currency}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {event.tiers.map((tier) => (
          <tr key={tier.id}>
            <th scope="row">{tier.name}</th>
            {event.accepted_currencies.map((currency) => (
              <td key={currency}>
                <PriceCell
                  tier={tier}
                  currency={currency}
                  busy={busy}
                  onSetPrice={onSetPrice}
                  onClearPrice={onClearPrice}
                  onToggleExcluded={onToggleExcluded}
                />
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PriceCell({
  tier,
  currency,
  busy,
  onSetPrice,
  onClearPrice,
  onToggleExcluded,
}: {
  tier: Tier;
  currency: Currency;
  busy: boolean;
  onSetPrice: (tierId: string, currency: Currency, minor: number) => void;
  onClearPrice: (tierId: string, currency: Currency) => void;
  onToggleExcluded: (tier: Tier, currency: Currency) => void;
}) {
  const stored = priceIn(tier, currency);
  const excluded = tier.excluded_currencies.includes(currency);
  const [draft, setDraft] = useState(stored === null ? "" : String(stored));

  useEffect(() => {
    setDraft(stored === null ? "" : String(stored));
  }, [stored]);

  const inputId = `price-${tier.id}-${currency}`;
  const excludeId = `exclude-${tier.id}-${currency}`;

  return (
    <>
      <label htmlFor={inputId} className="visually-hidden">
        {tier.name} price in {currency}
      </label>
      <input
        id={inputId}
        type="number"
        min={0}
        step={1}
        disabled={busy || excluded}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => {
          if (draft === "") {
            if (stored !== null) onClearPrice(tier.id, currency);
            return;
          }
          const minor = Number(draft);
          if (Number.isInteger(minor) && minor >= 0 && minor !== stored) {
            onSetPrice(tier.id, currency, minor);
          }
        }}
      />
      <input
        id={excludeId}
        type="checkbox"
        checked={excluded}
        disabled={busy}
        onChange={() => onToggleExcluded(tier, currency)}
      />
      <label htmlFor={excludeId}>Excluded</label>
    </>
  );
}

function AddTier({ busy, onAdd }: { busy: boolean; onAdd: (name: string) => void }) {
  const [name, setName] = useState("");
  return (
    <form
      aria-label="Add a tier"
      onSubmit={(event) => {
        event.preventDefault();
        onAdd(name.trim());
        setName("");
      }}
    >
      <p>
        <label htmlFor="tier-name">New tier</label>
        <input
          id="tier-name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          required
        />
      </p>
      <button type="submit" disabled={busy || name.trim().length === 0}>
        Add tier
      </button>
    </form>
  );
}

function CancelEvent({
  busy,
  onCancel,
}: {
  busy: boolean;
  onCancel: (reason: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");

  if (!open) {
    return (
      <button type="button" disabled={busy} onClick={() => setOpen(true)}>
        Cancel event…
      </button>
    );
  }

  return (
    <section role="dialog" aria-modal="true" aria-labelledby="cancel-heading">
      <h2 id="cancel-heading">Cancel this event</h2>
      <p role="alert">
        Every ticket is voided and every holder is emailed — including guests, not just the
        people who bought. Refunds and any redeemed points are handled separately by the
        finance team.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onCancel(reason.trim());
          setOpen(false);
        }}
      >
        <p>
          <label htmlFor="cancel-reason">Reason</label>
          <input
            id="cancel-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            aria-describedby="cancel-reason-note"
          />
          <span id="cancel-reason-note">Included in the email to every holder.</span>
        </p>
        <button type="submit" disabled={busy}>
          Cancel the event
        </button>{" "}
        <button type="button" onClick={() => setOpen(false)} disabled={busy}>
          Keep it
        </button>
      </form>
    </section>
  );
}
