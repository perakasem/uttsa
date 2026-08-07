/**
 * The exec event list (F-EVT-01, F-EVT-02).
 *
 * Shows drafts, which the member list never does. The status column is words rather than a
 * colour, and a draft says so plainly — an exec who cannot tell at a glance whether an
 * event is live is an exec who publishes twice or not at all.
 */
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError, newIdempotencyKey } from "../../api/client";
import type { EventStatus, EventSummary } from "../../api/client";

type Filter = EventStatus | "all";

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function EventList() {
  const [filter, setFilter] = useState<Filter>("all");
  const [rows, setRows] = useState<EventSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setRows(null);
    api
      .execEvents(filter === "all" ? undefined : filter)
      .then((next) => {
        setRows(next);
        setError(null);
      })
      .catch((caught) => setError((caught as ApiError).message));
  }, [filter]);

  useEffect(load, [load]);

  async function create(form: NewEventFields) {
    setBusy(true);
    setError(null);
    try {
      await api.createEvent(
        {
          title_en: form.title_en,
          starts_at: new Date(form.starts_at).toISOString(),
          ends_at: new Date(form.ends_at).toISOString(),
          capacity: form.capacity,
          venue: form.venue || null,
          // CAD-only unless THB is deliberately enabled (§6.2). The editor is where that
          // choice is made, and F-EVT-11 is what checks it at publish.
          accepted_currencies: ["CAD"],
        },
        newIdempotencyKey(),
      );
      setCreating(false);
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <h1>Events</h1>

      <form aria-label="Filter events" onSubmit={(event) => event.preventDefault()}>
        <p>
          <label htmlFor="event-status">Status</label>
          <select
            id="event-status"
            value={filter}
            onChange={(event) => setFilter(event.target.value as Filter)}
          >
            <option value="all">All</option>
            <option value="draft">Draft</option>
            <option value="published">Published</option>
            <option value="closed">Closed</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </p>
      </form>

      {error && <p role="alert">{error}</p>}

      <p>
        <button type="button" onClick={() => setCreating(true)} disabled={busy}>
          New event
        </button>
      </p>

      {creating && (
        <NewEventForm busy={busy} onCancel={() => setCreating(false)} onSubmit={create} />
      )}

      {rows === null && !error && <p>Loading…</p>}
      {rows !== null && rows.length === 0 && <p>Nothing in this view.</p>}

      {rows !== null && rows.length > 0 && (
        <table>
          <caption>
            {rows.length} event{rows.length === 1 ? "" : "s"}
          </caption>
          <thead>
            <tr>
              <th scope="col">Event</th>
              <th scope="col">Starts</th>
              <th scope="col">Status</th>
              <th scope="col">Visibility</th>
              <th scope="col">Seats</th>
              <th scope="col">Currencies</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <Link to={`/exec/events/${row.id}`}>{row.title_en}</Link>
                </td>
                <td>{formatDateTime(row.starts_at)}</td>
                <td>{row.status}</td>
                <td>{row.visibility.replace("_", " ")}</td>
                <td>
                  {row.seats_taken} / {row.capacity}
                </td>
                {/* Listed, never summed: the two are separate economies (§6.2). */}
                <td>{row.accepted_currencies.join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}

interface NewEventFields {
  title_en: string;
  starts_at: string;
  ends_at: string;
  capacity: number;
  venue: string;
}

function NewEventForm({
  busy,
  onCancel,
  onSubmit,
}: {
  busy: boolean;
  onCancel: () => void;
  onSubmit: (fields: NewEventFields) => void;
}) {
  const [fields, setFields] = useState<NewEventFields>({
    title_en: "",
    starts_at: "",
    ends_at: "",
    capacity: 50,
    venue: "",
  });

  return (
    <section role="dialog" aria-modal="true" aria-labelledby="new-event-heading">
      <h2 id="new-event-heading">New event</h2>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit(fields);
        }}
      >
        <p>
          <label htmlFor="title_en">Title</label>
          <input
            id="title_en"
            required
            value={fields.title_en}
            onChange={(event) => setFields({ ...fields, title_en: event.target.value })}
          />
        </p>
        <p>
          <label htmlFor="starts_at">Starts</label>
          <input
            id="starts_at"
            type="datetime-local"
            required
            value={fields.starts_at}
            onChange={(event) => setFields({ ...fields, starts_at: event.target.value })}
          />
        </p>
        <p>
          <label htmlFor="ends_at">Ends</label>
          <input
            id="ends_at"
            type="datetime-local"
            required
            value={fields.ends_at}
            onChange={(event) => setFields({ ...fields, ends_at: event.target.value })}
          />
        </p>
        <p>
          <label htmlFor="venue">Venue</label>
          <input
            id="venue"
            value={fields.venue}
            onChange={(event) => setFields({ ...fields, venue: event.target.value })}
          />
        </p>
        <p>
          <label htmlFor="capacity">Capacity</label>
          <input
            id="capacity"
            type="number"
            min={1}
            required
            value={fields.capacity}
            onChange={(event) =>
              setFields({ ...fields, capacity: Number(event.target.value) })
            }
          />
        </p>
        <p role="note">
          The event is created as a draft, accepting CAD. Add tiers and prices next; you can
          enable THB in the editor.
        </p>
        <button type="submit" disabled={busy}>
          Create draft
        </button>{" "}
        <button type="button" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </form>
    </section>
  );
}
