"""Scheduled maintenance: memberships (F-MEM-05) and events (F-EVT-04, F-EVT-05).

`docs/plan.md` lists hold expiry and waitlist promotion as pg_cron work. They are here
instead, and the reason is the same one recorded below for the membership job: **waitlist
promotion sends email, and pg_cron has no email.** Splitting expiry into a database function
and promotion into Python would give one fact — "this seat is free and has been offered to
somebody" — two writers that can disagree, with the failure mode being a seat released by
the database that nobody was ever told about.

--- membership maintenance ---

Two transitions, one owner. Expiring a term is pure SQL and could have been a pg_cron
function; sending the 14-day notice cannot, because pg_cron has no email. Splitting them
across two schedulers would give the same fact two writers that can disagree — one having
run and the other not — so both live here and run in one pass.

This runs as `app`: expiring a membership and sending a notice are both things the
application is allowed to do. Nothing here needs `DATABASE_ADMIN_URL`; the account purge
(which deletes `auth.users` rows) is the job that does, and it is deliberately separate.

Correctness does not depend on this having run. `effective_status()` derives expiry from
`term_expiry` on every read, so a missed night costs a stale flag and a late email, never
an authorization decision (F-MEM-05).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import Actor, write_audit
from api.config import Settings
from api.email import EmailSender
from api.emails import templates


@dataclass(frozen=True)
class MaintenanceReport:
    expired: int
    notices_sent: int


async def run_membership_maintenance(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    today: datetime.date | None = None,
) -> MaintenanceReport:
    today = today or datetime.date.today()
    system = Actor.system("membership-maintenance")

    # 1. Terms that have ended. `status = 'active'` keeps this off suspended members: a
    #    suspension is an exec's decision and expiry must not quietly overwrite it.
    expired = (
        await session.execute(
            text(
                "UPDATE member SET status = 'expired'"
                " WHERE term_expiry < :today AND status = 'active'"
                " RETURNING user_id, membership_id, term_expiry"
            ),
            {"today": today},
        )
    ).all()

    for user_id, membership_id, term_expiry in expired:
        await write_audit(
            session,
            system,
            action="membership.expired",
            entity_type="member",
            entity_id=user_id,
            before={"status": "active"},
            after={
                "status": "expired",
                "membership_id": membership_id,
                "term_expiry": term_expiry.isoformat(),
            },
            source="system",
        )

    # 2. The 14-day notice. `expiry_notice_sent_at IS NULL` is what makes it fire once;
    #    renewal clears the stamp so next year's notice is sent again.
    horizon = today + datetime.timedelta(days=settings.expiry_notice_days)
    due = (
        await session.execute(
            text(
                "SELECT m.user_id, m.term_expiry, u.email,"
                "       coalesce(u.preferred_name, u.name_en)"
                "  FROM member m JOIN users u ON u.id = m.user_id"
                " WHERE m.expiry_notice_sent_at IS NULL"
                "   AND m.term_expiry >= :today AND m.term_expiry <= :horizon"
                "   AND m.status = 'active'"
            ),
            {"today": today, "horizon": horizon},
        )
    ).all()

    renew_url = f"{settings.web_base_url.rstrip('/')}/portal"
    for user_id, term_expiry, email, name in due:
        await sender.send(
            templates.term_expiring(
                to=email,
                name=name,
                term_expiry=term_expiry,
                days_remaining=(term_expiry - today).days,
                renew_url=renew_url,
                privacy_notice_url=settings.privacy_notice_url,
            )
        )
        # Stamped after the send, so a provider outage means a retry tomorrow rather than
        # a member who silently never hears that their membership is about to lapse.
        await session.execute(
            text("UPDATE member SET expiry_notice_sent_at = now() WHERE user_id = :id"),
            {"id": user_id},
        )

    return MaintenanceReport(expired=len(expired), notices_sent=len(due))


@dataclass(frozen=True)
class EventMaintenanceReport:
    holds_expired: int
    seats_released: int
    offers_lapsed: int
    offers_made: int


async def run_event_maintenance(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
) -> EventMaintenanceReport:
    """Expire stale holds, lapse unclaimed offers, promote the waitlist (F-EVT-04, F-EVT-05).

    One pass, in this order, and the order is the point: expiring holds frees seats, lapsing
    offers frees the seats those offers were reserving, and only then is it correct to ask
    how many seats are actually available to promote into. Running promotion first would
    offer a seat that the next statement was about to release anyway, and offer nothing at
    all on the pass where it mattered.

    Runs as `app`. Nothing here needs a privileged connection: releasing a seat and sending
    a notice are both things the application does during a normal request.

    Correctness does not depend on this having run. A missed pass leaves a seat held slightly
    too long and an offer made slightly late; it never admits anyone, charges anyone, or
    changes an authorization decision.
    """
    system = Actor.system("event-maintenance")

    holds_expired, seats_released = await _expire_stale_holds(session, sender, settings, system)
    offers_lapsed = await _lapse_unclaimed_offers(session, system)
    offers_made = await _promote_waitlists(session, sender, settings, system)

    return EventMaintenanceReport(
        holds_expired=holds_expired,
        seats_released=seats_released,
        offers_lapsed=offers_lapsed,
        offers_made=offers_made,
    )


async def _expire_stale_holds(
    session: AsyncSession, sender: EmailSender, settings: Settings, system: Actor
) -> tuple[int, int]:
    """`awaiting_payment` orders past their 24h window (F-EVT-04).

    **`pending_verification` is never touched.** Those orders have a payment proof attached
    and hold their seats indefinitely until a finance officer decides; they carry a null
    `hold_expires_at`, and the status filter is the second guard on top of that. Expiring
    one would release the seats of somebody who has already paid.
    """
    expired = (
        await session.execute(
            text(
                "UPDATE \"order\" SET status = 'expired'"
                " WHERE status = 'awaiting_payment'"
                "   AND hold_expires_at IS NOT NULL AND hold_expires_at < now()"
                " RETURNING id, member_id, reference_code"
            )
        )
    ).all()
    if not expired:
        return 0, 0

    seats_released = 0
    for order_id, member_id, reference_code in expired:
        released = (
            await session.execute(
                text(
                    "UPDATE ticket SET status = 'voided'"
                    " WHERE order_id = :order_id AND status <> 'voided'"
                    " RETURNING id, event_id"
                ),
                {"order_id": order_id},
            )
        ).all()
        seats_released += len(released)

        await write_audit(
            session,
            system,
            action="order.hold_expired",
            entity_type="order",
            entity_id=order_id,
            before={"status": "awaiting_payment"},
            after={"status": "expired", "seats_released": len(released)},
            source="system",
        )

        # The order carries no event_id (PRD §11) — the link runs through its tickets, and
        # that is deliberate. A voided ticket still names its event, so this still resolves.
        recipient = (
            await session.execute(
                text(
                    "SELECT u.email, coalesce(u.preferred_name, u.name_en) AS name,"
                    "       (SELECT e.title_en FROM ticket t JOIN event e ON e.id = t.event_id"
                    "         WHERE t.order_id = :order_id LIMIT 1) AS title"
                    "  FROM users u WHERE u.id = :member_id"
                ),
                {"order_id": order_id, "member_id": member_id},
            )
        ).one_or_none()
        if recipient is not None and recipient.title is not None:
            await sender.send(
                templates.hold_expired(
                    to=recipient.email,
                    name=recipient.name,
                    event_title=recipient.title,
                    reference_code=reference_code,
                    privacy_notice_url=settings.privacy_notice_url,
                )
            )

    return len(expired), seats_released


async def _lapse_unclaimed_offers(session: AsyncSession, system: Actor) -> int:
    """An offer or claim whose window closed passes to the next in line (F-EVT-05).

    The seat is not released here — it is simply no longer reserved for this member, and
    `_promote_waitlists` (running next, in the same pass) hands it to whoever is now head
    of the queue.

    **`claimed` is swept alongside `offered`.** Both hold a seat that has no ticket behind
    it, and `_promote_one_event` counts both against capacity, so both need a way out. A
    claim that never reaches checkout used to hold its seat indefinitely; chunk 4 gave the
    claim its own expiry (the claim route re-stamps `claim_expires_at` on the way in) and
    this is the sweep that acts on it. An entry that did reach checkout is `converted` and
    is matched by neither filter.
    """
    # The CTE is not decoration: `RETURNING` on an UPDATE yields the **new** row, so
    # selecting `status` there would record every lapse as going from 'expired' to
    # 'expired'. The old value has to be read before the write.
    lapsed = (
        await session.execute(
            text(
                "WITH lapsing AS ("
                "  SELECT id, status::text AS previous FROM waitlist_entry"
                "   WHERE status IN ('offered', 'claimed')"
                "     AND claim_expires_at IS NOT NULL AND claim_expires_at < now()"
                "   FOR UPDATE"
                ")"
                " UPDATE waitlist_entry w SET status = 'expired'"
                "   FROM lapsing l WHERE w.id = l.id"
                " RETURNING w.id, w.event_id, l.previous"
            )
        )
    ).all()
    for entry_id, event_id, previous in lapsed:
        await write_audit(
            session,
            system,
            action="waitlist.offer_lapsed",
            entity_type="waitlist_entry",
            entity_id=entry_id,
            before={"status": previous},
            after={"status": "expired", "event_id": str(event_id)},
            source="system",
        )
    return len(lapsed)


async def _promote_waitlists(
    session: AsyncSession, sender: EmailSender, settings: Settings, system: Actor
) -> int:
    """Offer every free seat to the head of its queue, FIFO (F-EVT-05)."""
    candidates = (
        await session.execute(
            text(
                "SELECT DISTINCT e.id FROM event e JOIN waitlist_entry w ON w.event_id = e.id"
                " WHERE e.status = 'published' AND e.ends_at >= now()"
                "   AND w.status = 'waiting'"
                " ORDER BY e.id"
            )
        )
    ).scalars()

    offers_made = 0
    for event_id in candidates:
        offers_made += await _promote_one_event(session, sender, settings, system, event_id)
    return offers_made


async def _promote_one_event(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    system: Actor,
    event_id: object,
) -> int:
    # The same lock the hold path takes (api/holds.py). Without it this job and a live
    # checkout can both look at the last seat and both conclude it is theirs — the job
    # offering it to the head of the queue while a buyer walks off with it.
    event = (
        await session.execute(
            text(
                "SELECT capacity, title_en, starts_at, waitlist_claim_hours"
                "  FROM event WHERE id = :id FOR UPDATE"
            ),
            {"id": event_id},
        )
    ).one()

    taken = (
        await session.execute(
            text("SELECT count(*) FROM ticket WHERE event_id = :id AND status <> 'voided'"),
            {"id": event_id},
        )
    ).scalar_one()

    # An offered *or claimed* entry is holding a seat for someone even though no ticket
    # exists yet. Counting `offered` is what stops the same seat being offered to the whole
    # queue at once; counting `claimed` is what stops it being offered out from under
    # somebody who has already accepted it — a claim becomes a ticket only when chunk 4's
    # checkout runs, and until then this row is the only record that the seat is spoken for.
    # Over-reserving a seat is recoverable; selling it twice is not.
    #
    # Chunk 4 handoff: a claim that never reaches checkout therefore holds its seat
    # indefinitely. Converting `claimed` into an order is that chunk's job, and it wants to
    # give the claim its own expiry at the same time.
    outstanding = (
        await session.execute(
            text(
                "SELECT count(*) FROM waitlist_entry"
                " WHERE event_id = :id AND status IN ('offered', 'claimed')"
            ),
            {"id": event_id},
        )
    ).scalar_one()

    free = int(event.capacity) - int(taken) - int(outstanding)
    if free <= 0:
        return 0

    head = (
        await session.execute(
            text(
                "SELECT w.id, w.member_id, u.email,"
                "       coalesce(u.preferred_name, u.name_en) AS name"
                "  FROM waitlist_entry w JOIN users u ON u.id = w.member_id"
                " WHERE w.event_id = :id AND w.status = 'waiting'"
                " ORDER BY w.position"
                " LIMIT :free"
            ),
            {"id": event_id, "free": free},
        )
    ).all()

    claim_base = f"{settings.web_base_url.rstrip('/')}/portal/waitlist"
    for entry_id, _member_id, email, name in head:
        claim_expires_at = (
            await session.execute(
                text(
                    "UPDATE waitlist_entry"
                    "   SET status = 'offered',"
                    "       claim_expires_at = now() + make_interval(hours => :hours)"
                    " WHERE id = :id AND status = 'waiting'"
                    " RETURNING claim_expires_at"
                ),
                {"id": entry_id, "hours": event.waitlist_claim_hours},
            )
        ).scalar_one()

        await write_audit(
            session,
            system,
            action="waitlist.seat_offered",
            entity_type="waitlist_entry",
            entity_id=entry_id,
            before={"status": "waiting"},
            after={
                "status": "offered",
                "event_id": str(event_id),
                "claim_expires_at": claim_expires_at.isoformat(),
            },
            source="system",
        )

        await sender.send(
            templates.waitlist_seat_offered(
                to=email,
                name=name,
                event_title=event.title_en,
                starts_at=event.starts_at,
                claim_expires_at=claim_expires_at,
                claim_url=f"{claim_base}/{entry_id}",
                privacy_notice_url=settings.privacy_notice_url,
            )
        )
        # Stamped after the send, exactly as the membership job stamps its expiry notice: a
        # provider outage must mean the offer is visibly un-notified, not a claim window
        # quietly burning down for someone who was never told it had started.
        await session.execute(
            text("UPDATE waitlist_entry SET notified_at = now() WHERE id = :id"),
            {"id": entry_id},
        )

    return len(head)
