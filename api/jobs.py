"""Scheduled maintenance: memberships (F-MEM-05), events (F-EVT-04, F-EVT-05) and the
finance nudges (F-PAY-08).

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
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import Actor, write_audit
from api.config import Settings
from api.db.models import UserRole
from api.domain.money import Currency, Money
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
    it, and `promote_one_event` counts both against capacity, so both need a way out. A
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
        offers_made += await promote_one_event(session, sender, settings, system, event_id)
    return offers_made


async def promote_one_event(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    system: Actor,
    event_id: object,
) -> int:
    """Offer any free seats at one event to the head of its waitlist. Returns offers made.

    Public because the finance reject path calls it too (`F-PAY-05`: "release seats,
    promote waitlist"). Freeing a seat and telling the next person about it is one fact,
    and splitting it across two callers is how a seat comes free that nobody hears about.
    """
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


# ======================================================================================
# Finance notifications (F-PAY-08)
#
# "Finance must be nudged, not trusted to poll" (PRD §7). Three notifications, and their
# difference is entirely about memory:
#
#   * the **digest** is stateless — it lists whatever is pending each time it runs, so the
#     cadence is the cron schedule's business and this module holds no clock;
#   * the **urgent notice** and the **36h escalation** are once-per-order, which is what
#     `order.urgent_notified_at` and `order.escalated_at` exist for. A job with no memory
#     would re-send both on every tick until somebody acted, and an officer who learns that
#     the urgent mail repeats stops reading it.
#
# Both stamps are written *after* the send, the same ordering the membership notice and the
# waitlist offer already use: a mail provider outage must cost a retry, never a silent loss.
# ======================================================================================

# F-PAY-08: "daily escalation to Admin for anything older than 36h". The clock is the one
# the queue itself displays as `waiting_hours` — time since the proof landed, falling back to
# order creation for an order that has been parked without one.
ESCALATION_HOURS = 36


@dataclass(frozen=True)
class FinanceNotificationReport:
    """`digests_sent` counts **emails**; the other two count **orders**.

    The digest is one message per officer about the whole queue, while the urgent notice and
    the escalation are about specific orders — and it is the order count that answers "did
    this one get its nudge", which is the question the stamps make checkable.
    """

    digests_sent: int
    urgent_sent: int
    escalations_sent: int


async def run_finance_notifications(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
) -> FinanceNotificationReport:
    """Nudge finance, and escalate to Admin what finance has not reached (F-PAY-08).

    Not pg_cron, for the reason this whole module exists: every one of these three passes is
    an email, and pg_cron has no email. Splitting the "which orders are overdue" half into a
    database function would give one fact two writers that can disagree.

    Runs as `app`. Correctness does not depend on this having run — a missed pass costs a
    late nudge, and never a seat, a ticket, or an authorization decision. The queue at
    `/exec/finance` is authoritative and always reachable.

    Urgent first, escalations second, digest last: the two targeted messages are the ones
    with deadlines attached, and the digest is a summary of a queue neither of them changed.
    """
    system = Actor.system("finance-notifications")
    queue_url = f"{settings.web_base_url.rstrip('/')}/exec/finance"

    urgent_sent = await _send_urgent_notices(session, sender, settings, system, queue_url)
    escalations_sent = await _send_escalations(session, sender, settings, system, queue_url)
    digests_sent = await _send_digest(session, sender, settings, queue_url)

    return FinanceNotificationReport(
        digests_sent=digests_sent,
        urgent_sent=urgent_sent,
        escalations_sent=escalations_sent,
    )


@dataclass(frozen=True)
class _PendingOrder:
    """One queue row, plus the id the stamps need. The templates only ever see `row`."""

    order_id: uuid.UUID
    row: templates.PendingVerification


async def _pending_rows(
    session: AsyncSession,
    *,
    only_urgent_unnotified: bool = False,
    unescalated_older_than_hours: int | None = None,
) -> list[_PendingOrder]:
    """Everything awaiting verification, soonest event first.

    The same shape as `api/routes/finance.py::verification_queue`, and deliberately so — a
    digest ordered differently from the screen it links to teaches the officer to distrust
    one of them. The `JOIN LATERAL` is what keeps an order's several tickets from multiplying
    its row; there is no `order.event_id` to join on, by design.

    `amount_due` is built as a `Money`, never an int: `templates` totals these per currency
    through `sum_by_currency`, and the type is what refuses to add CAD to THB.

    Both filters cast **both sides**. A bare `:param IS NULL` inside `text()` gives asyncpg
    nothing to infer a type from and raises `AmbiguousParameterError`, which reads like a
    driver bug and is a missing annotation.
    """
    rows = (
        await session.execute(
            text(
                "SELECT o.id, o.reference_code, o.currency::text AS currency,"
                "       o.amount_due_minor, o.urgent,"
                "       coalesce(u.preferred_name, u.name_en) AS buyer_name,"
                "       e.title_en, e.starts_at,"
                "       extract(epoch FROM now() - coalesce(p.uploaded_at, o.created_at))"
                "         / 3600 AS waiting_hours"
                '  FROM "order" o'
                "  JOIN users u ON u.id = o.member_id"
                "  JOIN LATERAL ("
                "        SELECT event_id FROM ticket WHERE order_id = o.id LIMIT 1"
                "  ) t ON true"
                "  JOIN event e ON e.id = t.event_id"
                "  LEFT JOIN LATERAL ("
                "        SELECT uploaded_at FROM payment_proof"
                "         WHERE order_id = o.id ORDER BY uploaded_at DESC LIMIT 1"
                "  ) p ON true"
                " WHERE o.status = 'pending_verification'"
                "   AND (NOT cast(:only_urgent AS boolean)"
                "        OR (o.urgent AND o.urgent_notified_at IS NULL))"
                "   AND (cast(:older_than_hours AS integer) IS NULL"
                "        OR (o.escalated_at IS NULL"
                "            AND coalesce(p.uploaded_at, o.created_at) <= now()"
                "                - make_interval(hours => cast(:older_than_hours AS integer))))"
                " ORDER BY e.starts_at ASC, o.created_at ASC"
            ),
            {
                "only_urgent": only_urgent_unnotified,
                "older_than_hours": unescalated_older_than_hours,
            },
        )
    ).all()

    return [
        _PendingOrder(
            order_id=row.id,
            row=templates.PendingVerification(
                reference_code=row.reference_code,
                buyer_name=row.buyer_name,
                event_title=row.title_en,
                starts_at=row.starts_at,
                amount_due=Money(row.amount_due_minor, Currency(row.currency)),
                waiting_hours=int(row.waiting_hours),
                urgent=row.urgent,
            ),
        )
        for row in rows
    ]


@dataclass(frozen=True)
class _Recipient:
    email: str
    name: str


async def _recipients(session: AsyncSession, role: UserRole) -> list[_Recipient]:
    """Everyone holding one role. `str()` on a str-mixin Enum is not its value — use `.value`."""
    rows = (
        await session.execute(
            text(
                "SELECT email, coalesce(preferred_name, name_en) AS name FROM users"
                " WHERE cast(:role AS user_role) = ANY(roles)"
                " ORDER BY email"
            ),
            {"role": role.value},
        )
    ).all()
    return [_Recipient(email=row.email, name=row.name) for row in rows]


async def _send_urgent_notices(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    system: Actor,
    queue_url: str,
) -> int:
    """An immediate, separate message per urgent order — not a line in the next digest.

    The digest runs on a cadence; an event 40 hours out does not. Sent to every finance
    officer, because §14 names a single officer as a pipeline risk and this is precisely the
    message that must not sit unread in one inbox.
    """
    pending = await _pending_rows(session, only_urgent_unnotified=True)
    if not pending:
        return 0

    officers = await _recipients(session, UserRole.FINANCE_OFFICER)
    for entry in pending:
        for officer in officers:
            await sender.send(
                templates.urgent_verification(
                    to=officer.email,
                    name=officer.name,
                    pending=entry.row,
                    queue_url=queue_url,
                    privacy_notice_url=settings.privacy_notice_url,
                )
            )
        # Stamped after the sends. An order with no officers to tell is stamped too: the
        # queue is what makes it visible, and re-running this every tick would not conjure
        # a recipient. `test_the_stamp_records_who_heard_about_it` reads the count back.
        await session.execute(
            text('UPDATE "order" SET urgent_notified_at = now() WHERE id = :id'),
            {"id": entry.order_id},
        )
        await write_audit(
            session,
            system,
            action="order.urgent_notified",
            entity_type="order",
            entity_id=entry.order_id,
            after={"reference_code": entry.row.reference_code, "officers": len(officers)},
            source="system",
        )

    return len(pending)


async def _send_escalations(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    system: Actor,
    queue_url: str,
) -> int:
    """Anything unverified for over 36 hours, to **Admin** rather than to finance.

    The thing being reported is that finance has not acted, so a message to finance would be
    addressed to the party the report is about. One mail per admin listing every stale order:
    a stalled pipeline is one situation, not N.
    """
    pending = await _pending_rows(session, unescalated_older_than_hours=ESCALATION_HOURS)
    if not pending:
        return 0

    admins = await _recipients(session, UserRole.ADMIN)
    for admin in admins:
        await sender.send(
            templates.verification_escalated(
                to=admin.email,
                name=admin.name,
                pending=[entry.row for entry in pending],
                queue_url=queue_url,
                privacy_notice_url=settings.privacy_notice_url,
            )
        )

    for entry in pending:
        await session.execute(
            text('UPDATE "order" SET escalated_at = now() WHERE id = :id'),
            {"id": entry.order_id},
        )
        await write_audit(
            session,
            system,
            action="order.escalated",
            entity_type="order",
            entity_id=entry.order_id,
            after={
                "reference_code": entry.row.reference_code,
                "waiting_hours": entry.row.waiting_hours,
                "admins": len(admins),
            },
            source="system",
        )

    return len(pending)


async def _send_digest(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    queue_url: str,
) -> int:
    """The recurring nudge to every finance officer. Returns the number of emails sent.

    **Silent when the queue is empty.** An officer taught that the four-hourly mail usually
    says "0 pending" stops opening the one that does not, which is the opposite of what a
    nudge is for. Stateless by design: no stamp, because "whatever is pending right now" is
    the entire contract, and a missed run self-corrects on the next one.
    """
    pending = await _pending_rows(session)
    if not pending:
        return 0

    officers = await _recipients(session, UserRole.FINANCE_OFFICER)
    for officer in officers:
        await sender.send(
            templates.finance_digest(
                to=officer.email,
                name=officer.name,
                pending=[entry.row for entry in pending],
                queue_url=queue_url,
                privacy_notice_url=settings.privacy_notice_url,
            )
        )
    return len(officers)
