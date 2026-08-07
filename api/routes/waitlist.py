"""The waitlist (F-EVT-05). FIFO, with a claim window.

Three things are deliberate:

*Position is assigned under the event row lock* — the same `FOR UPDATE` the hold path takes
(`api/holds.py`). Two members joining a full event at once would otherwise race to the same
`position`, and the unique index would reject one of them for a reason they cannot act on.

*Positions are never renumbered.* Someone leaving leaves a gap. FIFO is the ordering, not
the density, and renumbering on every departure is both a write amplification and a second
race on the one table where ordering is the whole product.

*Claiming carries no quoted price.* `F-EVT-05` requires price, points, and discount to be
recomputed at claim time; the way this code satisfies that is by never quoting anything to
carry forward. The claim marks the entry and hands back the event and tier context, and
chunk 4's checkout prices it from scratch.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import write_audit
from api.auth.dependencies import CurrentUser, require_active_member, require_roles
from api.auth.roles import has_any
from api.db.models import (
    EventStatus,
    EventVisibility,
    Member,
    TicketStatus,
    User,
    UserRole,
    WaitlistStatus,
)
from api.db.session import session_dependency

router = APIRouter(tags=["waitlist"])

ActiveMember = Annotated[Member, Depends(require_active_member)]
Organizer = Annotated[User, Depends(require_roles(UserRole.EXEC, UserRole.ADMIN))]
PRIVILEGED = (UserRole.EXEC, UserRole.FINANCE_OFFICER, UserRole.ADMIN)

NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such event")


class WaitlistEntryView(BaseModel):
    id: uuid.UUID
    event_id: uuid.UUID
    event_title: str
    starts_at: datetime.datetime
    position: int
    status: WaitlistStatus
    created_at: datetime.datetime
    notified_at: datetime.datetime | None
    claim_expires_at: datetime.datetime | None
    # Where in the queue among those still waiting — `position` is a monotonic ticket
    # number with gaps, and telling a member "you are number 47" when four people are
    # ahead of them is worse than telling them nothing.
    ahead_of_you: int | None = None


class QueueEntryView(BaseModel):
    """The exec's view of the queue. Names a member, so it is `View`-suffixed."""

    id: uuid.UUID
    member_id: uuid.UUID
    name_en: str
    email: str
    position: int
    status: WaitlistStatus
    created_at: datetime.datetime
    claim_expires_at: datetime.datetime | None


class ClaimResponse(BaseModel):
    """What the member needs to go and check out. No price — see the module docstring."""

    entry_id: uuid.UUID
    event_id: uuid.UUID
    status: WaitlistStatus
    claimed_at: datetime.datetime


async def _visible_event(session: AsyncSession, user: User, event_id: uuid.UUID) -> Any:
    """The event, or a 404 if this caller may not know it exists (F-EVT-01, F-EVT-09)."""
    row = (
        await session.execute(
            text(
                "SELECT id, title_en, starts_at, capacity, waitlist_enabled,"
                "       visibility::text AS visibility, status::text AS status,"
                "       waitlist_claim_hours"
                "  FROM event WHERE id = :id"
            ),
            {"id": event_id},
        )
    ).one_or_none()
    if row is None:
        raise NOT_FOUND
    if has_any(user.roles, PRIVILEGED):
        return row
    if EventStatus(row.status) is EventStatus.DRAFT:
        raise NOT_FOUND
    if EventVisibility(row.visibility) is EventVisibility.EXEC_ONLY:
        raise NOT_FOUND
    return row


@router.post(
    "/events/{event_id}/waitlist",
    response_model=WaitlistEntryView,
    status_code=status.HTTP_201_CREATED,
)
async def join_waitlist(
    event_id: uuid.UUID,
    user: CurrentUser,
    member: ActiveMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> WaitlistEntryView:
    """Join the back of the queue. Requires an **active** membership (F-MEM-05).

    Refused while seats remain: a waitlist that accepts people who could simply register
    is a queue for nothing, and it would let a member hold a queue place and a seat at once.
    """
    event = await _visible_event(session, user, event_id)
    if EventStatus(event.status) is not EventStatus.PUBLISHED:
        raise HTTPException(status_code=409, detail="the event is not open")
    if not event.waitlist_enabled:
        raise HTTPException(status_code=409, detail="this event has no waitlist")

    # The same lock the hold path takes, for the same reason: the seat count and the queue
    # position are both derived state, and deriving either without the lock races.
    await session.execute(text("SELECT 1 FROM event WHERE id = :id FOR UPDATE"), {"id": event_id})

    taken = (
        await session.execute(
            text(
                "SELECT count(*) FROM ticket"
                " WHERE event_id = :id AND status <> cast(:voided AS ticket_status)"
            ),
            {"id": event_id, "voided": TicketStatus.VOIDED.value},
        )
    ).scalar_one()
    if int(taken) < event.capacity:
        raise HTTPException(
            status_code=409,
            detail=f"{event.capacity - int(taken)} seat(s) are still available — "
            "register instead of joining the waitlist",
        )

    existing = (
        await session.execute(
            text(
                "SELECT id FROM waitlist_entry"
                " WHERE event_id = :event_id AND member_id = :member_id"
                "   AND status IN ('waiting', 'offered')"
            ),
            {"event_id": event_id, "member_id": member.user_id},
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="you are already on this waitlist")

    entry_id = (
        await session.execute(
            text(
                "INSERT INTO waitlist_entry (event_id, member_id, position)"
                " VALUES (:event_id, :member_id,"
                # Monotonic, never renumbered. coalesce covers the first joiner.
                "         coalesce((SELECT max(position) FROM waitlist_entry"
                "                    WHERE event_id = :event_id), 0) + 1)"
                " RETURNING id"
            ),
            {"event_id": event_id, "member_id": member.user_id},
        )
    ).scalar_one()

    await write_audit(
        session,
        user,
        action="waitlist.joined",
        entity_type="waitlist_entry",
        entity_id=entry_id,
        after={"event_id": str(event_id)},
    )
    return await _entry_view(session, entry_id)


@router.delete("/events/{event_id}/waitlist", status_code=status.HTTP_204_NO_CONTENT)
async def leave_waitlist(
    event_id: uuid.UUID,
    user: CurrentUser,
    member: ActiveMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> None:
    """Leave. The entry is `released`, not deleted — rejoining puts you at the back."""
    entry_id = (
        await session.execute(
            text(
                "UPDATE waitlist_entry SET status = 'released'"
                " WHERE event_id = :event_id AND member_id = :member_id"
                "   AND status IN ('waiting', 'offered')"
                " RETURNING id"
            ),
            {"event_id": event_id, "member_id": member.user_id},
        )
    ).scalar_one_or_none()
    if entry_id is None:
        raise HTTPException(status_code=404, detail="you are not on this waitlist")

    await write_audit(
        session,
        user,
        action="waitlist.left",
        entity_type="waitlist_entry",
        entity_id=entry_id,
        after={"status": WaitlistStatus.RELEASED.value},
    )


@router.get("/me/waitlist", response_model=list[WaitlistEntryView])
async def my_waitlist(
    member: ActiveMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> list[WaitlistEntryView]:
    ids = (
        await session.execute(
            text(
                "SELECT w.id FROM waitlist_entry w JOIN event e ON e.id = w.event_id"
                " WHERE w.member_id = :member_id AND w.status IN ('waiting', 'offered')"
                " ORDER BY e.starts_at"
            ),
            {"member_id": member.user_id},
        )
    ).scalars()
    return [await _entry_view(session, entry_id) for entry_id in ids]


@router.post("/waitlist/{entry_id}/claim", response_model=ClaimResponse)
async def claim_seat(
    entry_id: uuid.UUID,
    user: CurrentUser,
    member: ActiveMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ClaimResponse:
    """Claim an offered seat within the window (F-EVT-05).

    The conditional UPDATE is the concurrency control and the expiry check at once: an
    entry that has lapsed, been claimed already, or belongs to someone else matches no row.

    **The claim window is re-stamped, so `claim_expires_at` now means the deadline to check
    out.** Before this, claiming was a terminal state that held a seat forever: the
    promotion job counts `claimed` against capacity (it must — no ticket exists yet), and
    nothing ever moved a claim on. A member who clicked "claim" and closed the tab took the
    seat out of circulation permanently. `run_event_maintenance` lapses these alongside
    unclaimed offers, and `orders.create_order` converts them.
    """
    claimed = (
        await session.execute(
            text(
                "UPDATE waitlist_entry"
                "   SET status = 'claimed', claimed_at = now(),"
                "       claim_expires_at = now() + make_interval(hours => ("
                "           SELECT waitlist_claim_hours FROM event WHERE id = event_id))"
                " WHERE id = :id AND member_id = :member_id AND status = 'offered'"
                "   AND claim_expires_at > now()"
                " RETURNING event_id, claimed_at, claim_expires_at"
            ),
            {"id": entry_id, "member_id": member.user_id},
        )
    ).one_or_none()
    if claimed is None:
        raise _claim_refusal(await _peek(session, entry_id, member.user_id))

    await write_audit(
        session,
        user,
        action="waitlist.claimed",
        entity_type="waitlist_entry",
        entity_id=entry_id,
        before={"status": WaitlistStatus.OFFERED.value},
        after={"status": WaitlistStatus.CLAIMED.value},
    )
    return ClaimResponse(
        entry_id=entry_id,
        event_id=claimed.event_id,
        status=WaitlistStatus.CLAIMED,
        claimed_at=claimed.claimed_at,
    )


@router.get("/exec/events/{event_id}/waitlist", response_model=list[QueueEntryView])
async def read_queue(
    event_id: uuid.UUID,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> list[QueueEntryView]:
    """The queue in FIFO order — who is next, and whose offer is running out."""
    rows = (
        await session.execute(
            text(
                "SELECT w.id, w.member_id, u.name_en, u.email, w.position,"
                "       w.status::text AS status, w.created_at, w.claim_expires_at"
                "  FROM waitlist_entry w JOIN users u ON u.id = w.member_id"
                " WHERE w.event_id = :event_id AND w.status IN ('waiting', 'offered')"
                " ORDER BY w.position"
            ),
            {"event_id": event_id},
        )
    ).all()
    return [
        QueueEntryView(
            id=r.id,
            member_id=r.member_id,
            name_en=r.name_en,
            email=r.email,
            position=r.position,
            status=WaitlistStatus(r.status),
            created_at=r.created_at,
            claim_expires_at=r.claim_expires_at,
        )
        for r in rows
    ]


async def _entry_view(session: AsyncSession, entry_id: uuid.UUID) -> WaitlistEntryView:
    row = (
        await session.execute(
            text(
                "SELECT w.id, w.event_id, e.title_en, e.starts_at, w.position,"
                "       w.status::text AS status, w.created_at, w.notified_at,"
                "       w.claim_expires_at,"
                "       (SELECT count(*) FROM waitlist_entry ahead"
                "         WHERE ahead.event_id = w.event_id AND ahead.status = 'waiting'"
                "           AND ahead.position < w.position) AS ahead_of_you"
                "  FROM waitlist_entry w JOIN event e ON e.id = w.event_id"
                " WHERE w.id = :id"
            ),
            {"id": entry_id},
        )
    ).one()
    return WaitlistEntryView(
        id=row.id,
        event_id=row.event_id,
        event_title=row.title_en,
        starts_at=row.starts_at,
        position=row.position,
        status=WaitlistStatus(row.status),
        created_at=row.created_at,
        notified_at=row.notified_at,
        claim_expires_at=row.claim_expires_at,
        ahead_of_you=int(row.ahead_of_you),
    )


async def _peek(
    session: AsyncSession, entry_id: uuid.UUID, member_id: uuid.UUID
) -> tuple[str, datetime.datetime | None] | None:
    row = (
        await session.execute(
            text(
                "SELECT status::text AS status, claim_expires_at FROM waitlist_entry"
                " WHERE id = :id AND member_id = :member_id"
            ),
            {"id": entry_id, "member_id": member_id},
        )
    ).one_or_none()
    return (row.status, row.claim_expires_at) if row else None


def _claim_refusal(current: tuple[str, datetime.datetime | None] | None) -> HTTPException:
    """Word the failure. The claim itself was already decided by the UPDATE."""
    if current is None:
        # Also covers an entry belonging to somebody else: "not yours" and "not there" get
        # the same answer, so a member cannot enumerate other people's queue places.
        return HTTPException(status_code=404, detail="no such waitlist entry")
    entry_status, expires_at = current
    if entry_status == WaitlistStatus.OFFERED.value:
        return HTTPException(
            status_code=409,
            detail=f"the claim window closed at {expires_at:%Y-%m-%d %H:%M UTC}"
            if expires_at
            else "the claim window has closed",
        )
    if entry_status == WaitlistStatus.WAITING.value:
        return HTTPException(status_code=409, detail="no seat has been offered to you yet")
    return HTTPException(status_code=409, detail=f"this entry is already {entry_status}")
