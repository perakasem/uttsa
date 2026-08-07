"""Seat holds — the `F-EVT-04` primitive (with `F-GST-05`, `F-GST-10`).

**This is the only place seats are taken.** Everything else — checkout (chunk 4), a waitlist
claim, an exec POS sale (P2) — goes through `reserve_seats`.

Three properties, and all three are load-bearing:

*Capacity is a lock, never a read-then-write.* The event row is taken `FOR UPDATE` before
the seat count is read, so two buyers racing for the last seat serialize on it and the
second one sees the first one's ticket. A read-then-write here oversells the room, and the
symptom arrives at the door rather than in a test.

*An order holds `ticket_count` seats, not one.* The comparison is against `len(holders)`.
A guest order for four takes four seats at hold time (`F-GST-10`), not one at hold time and
three more at confirmation.

*Ticket rows exist at hold time, at status `pending`.* This is what makes the 9a/9b partial
unique indexes bite during checkout instead of 48 hours later when the QR is finally minted.
It is **not** issuance: `qr_token` stays null, no wallet pass exists, no email goes out.
Issuance is asynchronous and gated on a human (PRD §7).

This module takes no money. The caller has already created the order with a server-computed
`amount_due`; the `F-PAY-01` pricing formula arrives in chunk 4 and nothing here changes
when it does.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import EventStatus, TicketStatus
from api.domain.errors import CapacityExceeded, EventNotBookable, HolderConflict
from api.domain.money import Currency

# The two partial unique indexes that make one-ticket-per-person true (constraints 9a/9b).
MEMBER_INDEX = "ticket_one_per_member_per_event"
EMAIL_INDEX = "ticket_one_per_email_per_event"


@dataclass(frozen=True)
class HolderSpec:
    """Who a ticket is for. Three kinds, and the difference matters downstream.

    * **linked** — a member. Earns points at check-in (`F-PTS`), appears in comms audiences.
    * **unlinked** — a named guest with an email. Admitted at the door, earns nothing, is
      third-party PII the subject never consented to (`NFR-PRIV-04`).
    * **bearer** — no holder at all. The pass is shown by the buyer. A buyer's spare tickets
      are bearers; giving them the buyer's own address would violate index 9b.
    """

    user_id: uuid.UUID | None = None
    email: str | None = None
    name: str | None = None

    def __post_init__(self) -> None:
        # Constraint 13, restated in Python so a bad call fails at the call site rather
        # than as an opaque CheckViolation three frames down.
        if self.user_id is not None and self.email is None:
            raise ValueError("a linked holder always has an email (constraint 13)")

    @classmethod
    def linked(cls, user_id: uuid.UUID, email: str, name: str | None = None) -> HolderSpec:
        return cls(user_id=user_id, email=email, name=name)

    @classmethod
    def unlinked(cls, email: str, name: str) -> HolderSpec:
        return cls(user_id=None, email=email, name=name)

    @classmethod
    def bearer(cls) -> HolderSpec:
        return cls()

    @property
    def label(self) -> str:
        """How this holder is named in an error a human reads."""
        return self.name or self.email or "this guest"


async def seats_taken(session: AsyncSession, event_id: uuid.UUID) -> int:
    """Seats held or confirmed. Voided tickets are not seats (`F-EVT-04`)."""
    count = (
        await session.execute(
            text(
                "SELECT count(*) FROM ticket"
                " WHERE event_id = :event_id AND status <> cast(:voided AS ticket_status)"
            ),
            {"event_id": event_id, "voided": TicketStatus.VOIDED.value},
        )
    ).scalar_one()
    return int(count)


async def reserve_seats(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
    tier_id: uuid.UUID,
    order_id: uuid.UUID,
    currency: Currency,
    holders: list[HolderSpec],
) -> list[uuid.UUID]:
    """Hold one seat per holder, atomically. Returns the new ticket ids.

    Raises `EventNotBookable`, `CapacityExceeded`, or `HolderConflict`. Every one of them
    leaves the caller's transaction to be rolled back — this function never half-holds.
    """
    if not holders:
        raise ValueError("reserve_seats needs at least one holder")

    # FOR UPDATE first, before anything is read. This is the entire concurrency control.
    locked = (
        await session.execute(
            text("SELECT capacity, status::text FROM event WHERE id = :id FOR UPDATE"),
            {"id": event_id},
        )
    ).one_or_none()
    if locked is None:
        raise EventNotBookable("missing", "no such event")
    capacity, status = locked

    if status != EventStatus.PUBLISHED.value:
        # A draft has not been reviewed and a cancelled event has no seats to sell.
        raise EventNotBookable(status, f"the event is {status}, not published")

    taken = await seats_taken(session, event_id)
    remaining = capacity - taken
    if len(holders) > remaining:
        raise CapacityExceeded(requested=len(holders), remaining=max(remaining, 0))

    # One statement, so the whole party is held or none of it is. A per-holder loop would
    # leave the first two guests holding seats while the third collides.
    savepoint = await session.begin_nested()
    try:
        rows = (
            await session.execute(
                text(
                    "INSERT INTO ticket (order_id, event_id, tier_id, holder_user_id,"
                    "                    holder_email, holder_name, currency, status)"
                    " SELECT :order_id, :event_id, :tier_id, h.user_id, h.email, h.name,"
                    "        cast(:currency AS currency), cast(:status AS ticket_status)"
                    "   FROM unnest(cast(:user_ids AS uuid[]), cast(:emails AS text[]),"
                    "               cast(:names AS text[])) AS h(user_id, email, name)"
                    " RETURNING id"
                ),
                {
                    "order_id": order_id,
                    "event_id": event_id,
                    "tier_id": tier_id,
                    "currency": currency.value,
                    "status": TicketStatus.PENDING.value,
                    "user_ids": [h.user_id for h in holders],
                    "emails": [h.email for h in holders],
                    "names": [h.name for h in holders],
                },
            )
        ).scalars()
    except IntegrityError as exc:
        # The savepoint is what lets us ask *who* collided. Without it the transaction is
        # aborted and the only available error is the index name, which tells a member
        # nothing they can act on.
        await savepoint.rollback()
        raise await _holder_conflict(session, event_id, holders, exc) from exc

    await savepoint.commit()
    return list(rows)


async def release_seats(session: AsyncSession, order_id: uuid.UUID) -> int:
    """Void an order's tickets, freeing both the seat and the holder's identity.

    Voiding rather than deleting is deliberate: indexes 9a/9b exclude `voided`, so the seat
    is released *and* the guest becomes assignable again, while the row stays for the audit
    trail. Returns the number of seats released.
    """
    released = (
        await session.execute(
            text(
                "UPDATE ticket SET status = cast(:voided AS ticket_status)"
                " WHERE order_id = :order_id AND status <> cast(:voided AS ticket_status)"
                " RETURNING id"
            ),
            {"order_id": order_id, "voided": TicketStatus.VOIDED.value},
        )
    ).all()
    return len(released)


async def _holder_conflict(
    session: AsyncSession,
    event_id: uuid.UUID,
    holders: list[HolderSpec],
    exc: IntegrityError,
) -> Exception:
    """Turn a unique-index violation into an error naming the person who collided."""
    message = str(exc.orig)
    if MEMBER_INDEX not in message and EMAIL_INDEX not in message:
        return exc  # some other integrity failure — do not disguise it as a conflict

    for holder in holders:
        clash = (
            await session.execute(
                text(
                    "SELECT 1 FROM ticket"
                    " WHERE event_id = :event_id"
                    "   AND status <> cast(:voided AS ticket_status)"
                    # Both sides cast: asyncpg infers a bind's type from its use, and a
                    # bare `:param IS NOT NULL` gives it nothing to infer from.
                    "   AND (holder_user_id = cast(:user_id AS uuid)"
                    "        OR (cast(:email AS text) IS NOT NULL"
                    "            AND lower(holder_email) = lower(cast(:email AS text))))"
                    " LIMIT 1"
                ),
                {
                    "event_id": event_id,
                    "voided": TicketStatus.VOIDED.value,
                    "user_id": holder.user_id,
                    "email": holder.email,
                },
            )
        ).scalar_one_or_none()
        if clash is not None:
            return HolderConflict(holder.label)

    # The row appeared and vanished between the failure and this query, or two holders in
    # this same party name the same person. Either way the party is the conflict.
    return HolderConflict("one of the named guests")
