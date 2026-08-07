"""Event management and the member-facing event list (F-EVT-01..11).

§10 gives this surface to **Exec and Admin, never Finance**. That is a deliberate
separation of duties: an exec creates the event and sets the price, a finance officer
confirms the money. The same human may hold both roles; the system records which hat.

Two rules here are easy to get subtly wrong:

*Publishing is gated, not warned.* `publish_blockers` is the whole check and it returns
reasons, so an exec is told which cell to fill in rather than that something is wrong. A
half-priced matrix that publishes is a member picking a tier and hitting a null price.

*`exec_only` returns 404, never 403.* `F-EVT-09` is explicit: visibility gates who may
register, and an event a member may not see must not have its existence disclosed. A 403
tells them there is an exec dinner they were not invited to. So does a 200 with an error
body. Only 404 does not.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import write_audit
from api.auth.dependencies import CurrentUser, require_roles
from api.auth.roles import has_any
from api.config import Settings
from api.db.models import EventStatus, EventVisibility, TicketStatus, User, UserRole
from api.db.session import session_dependency
from api.domain.events import TierSpec, publish_blockers
from api.domain.money import Currency, MoneySchema
from api.emails import templates

router = APIRouter(tags=["events"])

# §10: create / edit / publish / cancel, and set the price matrix.
Organizer = Annotated[User, Depends(require_roles(UserRole.EXEC, UserRole.ADMIN))]

# Who may see an `exec_only` event at all (F-EVT-09).
PRIVILEGED = (UserRole.EXEC, UserRole.FINANCE_OFFICER, UserRole.ADMIN)

NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such event")


# --------------------------------------------------------------------------------------
# Wire models. `View` / `Response` suffixes are load-bearing: tests/test_rbac.py treats an
# unsuffixed model as a request body and fails it for declaring server-owned fields.
# --------------------------------------------------------------------------------------


class TierView(BaseModel):
    id: uuid.UUID
    name: str
    quantity: int | None
    sort_order: int
    excluded_currencies: list[Currency]
    prices: list[MoneySchema]


class EventSummaryView(BaseModel):
    id: uuid.UUID
    title_en: str
    title_th: str | None
    starts_at: datetime.datetime
    ends_at: datetime.datetime
    venue: str | None
    capacity: int
    seats_taken: int
    seats_remaining: int
    waitlist_enabled: bool
    accepted_currencies: list[Currency]
    visibility: EventVisibility
    status: EventStatus


class EventDetailView(EventSummaryView):
    description_en: str | None
    description_th: str | None
    points_earn: int
    allow_unlinked_guests: bool
    max_guests_per_order: int
    waitlist_claim_hours: int
    published_at: datetime.datetime | None
    cancelled_at: datetime.datetime | None
    cancellation_reason: str | None
    tiers: list[TierView]
    # Empty means publishable. Populated on the exec view so the editor can show the work
    # remaining before an exec clicks publish and is refused.
    publish_blockers: list[str] = []


class EventCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_en: str = Field(min_length=1, max_length=200)
    starts_at: datetime.datetime
    ends_at: datetime.datetime
    capacity: int = Field(ge=1)
    title_th: str | None = None
    description_en: str | None = None
    description_th: str | None = None
    venue: str | None = None
    waitlist_enabled: bool = False
    # CAD-only is the default; THB is a per-event opt-in (§6.2). Not a scope change — the
    # Money type stays dual and the no-conversion rule is unconditional either way.
    accepted_currencies: list[Currency] = [Currency.CAD]
    points_earn: int = Field(default=0, ge=0)
    allow_unlinked_guests: bool = True
    max_guests_per_order: int = Field(default=3, ge=0)
    visibility: EventVisibility = EventVisibility.MEMBERS_ONLY
    waitlist_claim_hours: int = Field(default=24, ge=1)


class EventUpdateRequest(BaseModel):
    """F-EVT-02 / F-EVT-10: everything here stays editable after publish, and is audited.

    Issued tickets are never retroactively repriced and in-flight orders keep the price
    quoted at checkout — which is why editing a `tier_price` touches no existing row.
    """

    model_config = ConfigDict(extra="forbid")

    title_en: str | None = Field(default=None, min_length=1, max_length=200)
    title_th: str | None = None
    description_en: str | None = None
    description_th: str | None = None
    venue: str | None = None
    starts_at: datetime.datetime | None = None
    ends_at: datetime.datetime | None = None
    capacity: int | None = Field(default=None, ge=1)
    waitlist_enabled: bool | None = None
    accepted_currencies: list[Currency] | None = None
    points_earn: int | None = Field(default=None, ge=0)
    allow_unlinked_guests: bool | None = None
    max_guests_per_order: int | None = Field(default=None, ge=0)
    visibility: EventVisibility | None = None
    waitlist_claim_hours: int | None = Field(default=None, ge=1)


class TierCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    quantity: int | None = Field(default=None, ge=1)
    sort_order: int = 0
    excluded_currencies: list[Currency] = []


class TierUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    quantity: int | None = Field(default=None, ge=1)
    sort_order: int | None = None
    excluded_currencies: list[Currency] | None = None


class PriceRequest(BaseModel):
    """One cell. The currency is in the path; the amount is minor units in that currency.

    There is deliberately no way to set two currencies in one call: every cell of the
    matrix is hand-entered (§6.2), and an endpoint taking a list invites a caller to derive
    the second from the first.
    """

    model_config = ConfigDict(extra="forbid")

    amount_minor: int = Field(ge=0)


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)


class PublishResponse(BaseModel):
    id: uuid.UUID
    status: EventStatus
    published_at: datetime.datetime


class CancelResponse(BaseModel):
    id: uuid.UUID
    status: EventStatus
    tickets_voided: int
    waitlist_released: int
    holders_notified: int


# --------------------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------------------

# Read by name, never by position: this list is long enough that inserting a column in the
# middle would silently shift every field after it into the wrong slot.
_EVENT_COLUMNS = (
    "e.id, e.title_en, e.title_th, e.description_en, e.description_th, e.starts_at,"
    " e.ends_at, e.venue, e.capacity, e.waitlist_enabled,"
    " e.accepted_currencies::text[] AS accepted_currencies,"
    " e.points_earn, e.allow_unlinked_guests, e.max_guests_per_order,"
    " e.visibility::text AS visibility, e.status::text AS status,"
    " e.waitlist_claim_hours, e.published_at, e.cancelled_at, e.cancellation_reason,"
    " (SELECT count(*) FROM ticket t"
    "   WHERE t.event_id = e.id AND t.status <> 'voided') AS seats_taken"
)


def _summary(row: Any) -> EventSummaryView:
    taken = int(row.seats_taken)
    return EventSummaryView(
        id=row.id,
        title_en=row.title_en,
        title_th=row.title_th,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        venue=row.venue,
        capacity=row.capacity,
        seats_taken=taken,
        seats_remaining=max(row.capacity - taken, 0),
        waitlist_enabled=row.waitlist_enabled,
        accepted_currencies=[Currency(c) for c in row.accepted_currencies],
        visibility=EventVisibility(row.visibility),
        status=EventStatus(row.status),
    )


def _detail(row: Any, tiers: list[TierView], blockers: list[str]) -> EventDetailView:
    return EventDetailView(
        **_summary(row).model_dump(),
        description_en=row.description_en,
        description_th=row.description_th,
        points_earn=row.points_earn,
        allow_unlinked_guests=row.allow_unlinked_guests,
        max_guests_per_order=row.max_guests_per_order,
        waitlist_claim_hours=row.waitlist_claim_hours,
        published_at=row.published_at,
        cancelled_at=row.cancelled_at,
        cancellation_reason=row.cancellation_reason,
        tiers=tiers,
        publish_blockers=blockers,
    )


async def _load_tiers(session: AsyncSession, event_id: uuid.UUID) -> list[TierView]:
    rows = (
        await session.execute(
            text(
                "SELECT t.id, t.name, t.quantity, t.sort_order,"
                "       t.excluded_currencies::text[] AS excluded_currencies,"
                "       coalesce("
                "         (SELECT array_agg(p.currency::text ORDER BY p.currency::text)"
                "            FROM tier_price p WHERE p.tier_id = t.id), '{}') AS priced,"
                "       coalesce("
                "         (SELECT array_agg(p.amount_minor ORDER BY p.currency::text)"
                "            FROM tier_price p WHERE p.tier_id = t.id), '{}') AS amounts"
                "  FROM ticket_tier t WHERE t.event_id = :event_id"
                " ORDER BY t.sort_order, t.name"
            ),
            {"event_id": event_id},
        )
    ).all()
    return [
        TierView(
            id=r.id,
            name=r.name,
            quantity=r.quantity,
            sort_order=r.sort_order,
            excluded_currencies=[Currency(c) for c in r.excluded_currencies],
            # `priced` and `amounts` are aggregated in the same currency order, so the zip
            # keeps each amount with the currency it was entered in. strict=True is what
            # makes a drift between the two aggregates fail loudly rather than mislabel a
            # price — the one bug in this file that money would silently absorb.
            prices=[
                MoneySchema(minor=minor, currency=Currency(code))
                for code, minor in zip(r.priced, r.amounts, strict=True)
            ],
        )
        for r in rows
    ]


async def _configured_point_currencies(session: AsyncSession) -> set[Currency]:
    """Which currencies have a `point_value` row (F-EVT-11)."""
    rows = (await session.execute(text("SELECT currency::text FROM point_value"))).scalars()
    return {Currency(c) for c in rows}


async def _blockers(
    session: AsyncSession, event_id: uuid.UUID, accepted: list[Currency], tiers: list[TierView]
) -> list[str]:
    return publish_blockers(
        accepted_currencies=accepted,
        tiers=[
            TierSpec(
                tier_id=t.id,
                name=t.name,
                sort_order=t.sort_order,
                excluded_currencies=frozenset(t.excluded_currencies),
                priced_currencies=frozenset(p.currency for p in t.prices),
            )
            for t in tiers
        ],
        configured_point_currencies=await _configured_point_currencies(session),
    )


def _may_see(user: User, visibility: EventVisibility, event_status: EventStatus) -> bool:
    """Whether this event exists *as far as this caller is concerned* (F-EVT-01, F-EVT-09)."""
    privileged = has_any(user.roles, PRIVILEGED)
    if privileged:
        return True
    if event_status is EventStatus.DRAFT:
        return False  # F-EVT-01: drafts are invisible to members
    return visibility is not EventVisibility.EXEC_ONLY


@router.get("/events", response_model=list[EventSummaryView])
async def list_events(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    include_past: Annotated[bool, Query()] = False,
) -> list[EventSummaryView]:
    """Published events this caller may see. `exec_only` events are absent, not hidden."""
    rows = (
        await session.execute(
            text(
                f"SELECT {_EVENT_COLUMNS} FROM event e"
                " WHERE e.status <> 'draft'"
                "   AND (cast(:include_past AS boolean) OR e.ends_at >= now())"
                " ORDER BY e.starts_at"
            ),
            {"include_past": include_past},
        )
    ).all()
    return [
        _summary(r)
        for r in rows
        if _may_see(user, EventVisibility(r.visibility), EventStatus(r.status))
    ]


@router.get("/exec/events", response_model=list[EventSummaryView])
async def list_events_for_exec(
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    event_status: Annotated[EventStatus | None, Query(alias="status")] = None,
) -> list[EventSummaryView]:
    """Every event including drafts, filterable by status."""
    rows = (
        await session.execute(
            text(
                f"SELECT {_EVENT_COLUMNS} FROM event e"
                # Both sides cast: a bare `:status IS NULL` gives asyncpg nothing to infer
                # the bind's type from and raises AmbiguousParameterError.
                " WHERE (cast(:status AS text) IS NULL"
                "        OR e.status = cast(:status AS event_status))"
                " ORDER BY e.starts_at DESC"
            ),
            {"status": event_status.value if event_status else None},
        )
    ).all()
    return [_summary(r) for r in rows]


@router.get("/events/{event_id}", response_model=EventDetailView)
async def get_event(
    event_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """One event. **404 — never 403 — when the caller may not see it** (F-EVT-09)."""
    row = await _row(session, event_id)
    if row is None or not _may_see(user, EventVisibility(row.visibility), EventStatus(row.status)):
        raise NOT_FOUND

    tiers = await _load_tiers(session, event_id)
    # Blockers are exec-facing work-in-progress; a member has no use for them and no
    # business knowing the matrix is half-entered.
    blockers = (
        await _blockers(session, event_id, [Currency(c) for c in row.accepted_currencies], tiers)
        if has_any(user.roles, PRIVILEGED)
        else []
    )
    return _detail(row, tiers, blockers)


async def _row(session: AsyncSession, event_id: uuid.UUID) -> Any:
    return (
        await session.execute(
            text(f"SELECT {_EVENT_COLUMNS} FROM event e WHERE e.id = :id"), {"id": event_id}
        )
    ).one_or_none()


async def _require_event(session: AsyncSession, event_id: uuid.UUID) -> Any:
    row = await _row(session, event_id)
    if row is None:
        raise NOT_FOUND
    return row


# --------------------------------------------------------------------------------------
# Writes
# --------------------------------------------------------------------------------------


@router.post("/exec/events", response_model=EventDetailView, status_code=status.HTTP_201_CREATED)
async def create_event(
    body: EventCreateRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """Create a draft. Nothing is visible to a member until publish (F-EVT-01)."""
    if body.ends_at <= body.starts_at:
        raise HTTPException(status_code=400, detail="ends_at must be after starts_at")
    if not body.accepted_currencies:
        raise HTTPException(status_code=400, detail="an event must accept at least one currency")

    event_id = (
        await session.execute(
            text(
                "INSERT INTO event (title_en, title_th, description_en, description_th,"
                "  starts_at, ends_at, venue, capacity, waitlist_enabled, accepted_currencies,"
                "  points_earn, allow_unlinked_guests, max_guests_per_order, visibility,"
                "  status, waitlist_claim_hours)"
                " VALUES (:title_en, :title_th, :description_en, :description_th,"
                "  :starts_at, :ends_at, :venue, :capacity, :waitlist_enabled,"
                "  cast(:accepted_currencies AS currency[]), :points_earn,"
                "  :allow_unlinked_guests, :max_guests_per_order,"
                "  cast(:visibility AS event_visibility), 'draft', :waitlist_claim_hours)"
                " RETURNING id"
            ),
            {
                **body.model_dump(exclude={"accepted_currencies", "visibility"}),
                "accepted_currencies": [c.value for c in body.accepted_currencies],
                "visibility": body.visibility.value,
            },
        )
    ).scalar_one()

    await write_audit(
        session,
        organizer,
        action="event.created",
        entity_type="event",
        entity_id=event_id,
        after={"title_en": body.title_en, "status": EventStatus.DRAFT.value},
    )
    return await _detail_response(session, event_id)


@router.patch("/exec/events/{event_id}", response_model=EventDetailView)
async def update_event(
    event_id: uuid.UUID,
    body: EventUpdateRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """Edit, including after publish (F-EVT-02, F-EVT-10). Audited with before/after.

    Tightening `visibility`, `accepted_currencies`, `allow_unlinked_guests` or
    `max_guests_per_order` never invalidates an already-issued ticket — this touches the
    event row and nothing else.
    """
    row = await _require_event(session, event_id)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return await _detail_response(session, event_id)

    if EventStatus(row.status) is EventStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="a cancelled event cannot be edited")

    before = _summary(row).model_dump(mode="json")

    assignments = []
    params: dict[str, object] = {"id": event_id}
    for field_name, value in changes.items():
        if field_name == "accepted_currencies":
            assignments.append("accepted_currencies = cast(:accepted_currencies AS currency[])")
            params["accepted_currencies"] = [c.value for c in body.accepted_currencies or []]
        elif field_name == "visibility":
            assignments.append("visibility = cast(:visibility AS event_visibility)")
            params["visibility"] = value.value
        else:
            assignments.append(f"{field_name} = :{field_name}")
            params[field_name] = value

    await session.execute(text(f"UPDATE event SET {', '.join(assignments)} WHERE id = :id"), params)

    updated = await _require_event(session, event_id)
    await write_audit(
        session,
        organizer,
        action="event.updated",
        entity_type="event",
        entity_id=event_id,
        before=before,
        after=_summary(updated).model_dump(mode="json"),
    )
    return await _detail_response(session, event_id)


@router.post("/exec/events/{event_id}/publish", response_model=PublishResponse)
async def publish_event(
    event_id: uuid.UUID,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> PublishResponse:
    """A distinct, audited action (F-EVT-01), gated on a complete matrix (F-EVT-03/11)."""
    row = await _require_event(session, event_id)
    current = EventStatus(row.status)
    if current is not EventStatus.DRAFT:
        raise HTTPException(status_code=409, detail=f"the event is already {current.value}")

    tiers = await _load_tiers(session, event_id)
    blockers = await _blockers(
        session,
        event_id,
        [Currency(c) for c in row.accepted_currencies],
        tiers,
    )
    if blockers:
        # A list, not a first-failure: an exec fixing one cell per round trip through a
        # six-cell matrix is how "publish is broken" gets reported.
        raise HTTPException(status_code=400, detail={"publish_blockers": blockers})

    published_at = (
        await session.execute(
            text(
                "UPDATE event SET status = 'published', published_at = now()"
                " WHERE id = :id AND status = 'draft' RETURNING published_at"
            ),
            {"id": event_id},
        )
    ).scalar_one_or_none()
    if published_at is None:
        raise HTTPException(status_code=409, detail="the event was published concurrently")

    await write_audit(
        session,
        organizer,
        action="event.published",
        entity_type="event",
        entity_id=event_id,
        before={"status": EventStatus.DRAFT.value},
        after={"status": EventStatus.PUBLISHED.value},
    )
    return PublishResponse(id=event_id, status=EventStatus.PUBLISHED, published_at=published_at)


@router.post("/exec/events/{event_id}/cancel", response_model=CancelResponse)
async def cancel_event(
    event_id: uuid.UUID,
    body: CancelRequest,
    request: Request,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> CancelResponse:
    """Cancel: void tickets, release seats and waitlist, audit, notify every holder.

    `F-EVT-06` also requires reversing redeemed points, opening refunds (`F-PAY-10`), and
    invalidating Wallet passes. Those need the points ledger (chunk 7), the refund path
    (chunk 5), and the pass service (chunk 6) — none of which exist yet. They are named
    here rather than silently skipped, and `tests/test_events.py` records the gap.

    Notification goes to every **ticket holder**, not just buyers. A bearer ticket has no
    holder, so its notice goes to the buyer — who is the person actually holding the pass.
    """
    settings: Settings = request.app.state.settings
    row = await _require_event(session, event_id)
    current = EventStatus(row.status)
    if current is EventStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="the event is already cancelled")
    if current is EventStatus.DRAFT:
        # A draft was never visible and sold nothing. Deleting or leaving it are both
        # sensible; cancelling it is a status that means something it did not do.
        raise HTTPException(status_code=409, detail="a draft event has nothing to cancel")

    # Recipients are read BEFORE the void, because the void is what makes them un-findable
    # as holders. coalesce to the buyer's address covers bearer tickets.
    recipients = (
        await session.execute(
            text(
                "SELECT DISTINCT"
                "  coalesce(t.holder_email, buyer.email) AS address,"
                "  coalesce(t.holder_name, buyer.preferred_name, buyer.name_en) AS name"
                "  FROM ticket t"
                '  JOIN "order" o ON o.id = t.order_id'
                "  JOIN users buyer ON buyer.id = o.member_id"
                " WHERE t.event_id = :event_id"
                "   AND t.status <> cast(:voided AS ticket_status)"
                "   AND coalesce(t.holder_email, buyer.email) IS NOT NULL"
            ),
            {"event_id": event_id, "voided": TicketStatus.VOIDED.value},
        )
    ).all()

    voided = (
        await session.execute(
            text(
                "UPDATE ticket SET status = cast(:voided AS ticket_status)"
                " WHERE event_id = :event_id AND status <> cast(:voided AS ticket_status)"
                " RETURNING id"
            ),
            {"event_id": event_id, "voided": TicketStatus.VOIDED.value},
        )
    ).all()

    released = (
        await session.execute(
            text(
                "UPDATE waitlist_entry SET status = 'released'"
                " WHERE event_id = :event_id AND status IN ('waiting', 'offered')"
                " RETURNING id"
            ),
            {"event_id": event_id},
        )
    ).all()

    await session.execute(
        text(
            "UPDATE event SET status = 'cancelled', cancelled_at = now(),"
            "                 cancellation_reason = :reason"
            " WHERE id = :id"
        ),
        {"id": event_id, "reason": body.reason},
    )

    await write_audit(
        session,
        organizer,
        action="event.cancelled",
        entity_type="event",
        entity_id=event_id,
        before={"status": current.value},
        after={
            "status": EventStatus.CANCELLED.value,
            "reason": body.reason,
            "tickets_voided": len(voided),
            "waitlist_released": len(released),
        },
    )

    for address, name in recipients:
        await request.app.state.email_sender.send(
            templates.event_cancelled(
                to=address,
                name=name,
                event_title=row.title_en,
                starts_at=row.starts_at,
                reason=body.reason,
                privacy_notice_url=settings.privacy_notice_url,
            )
        )

    return CancelResponse(
        id=event_id,
        status=EventStatus.CANCELLED,
        tickets_voided=len(voided),
        waitlist_released=len(released),
        holders_notified=len(recipients),
    )


# --------------------------------------------------------------------------------------
# Tiers and the price matrix (F-EVT-03, F-EVT-07)
# --------------------------------------------------------------------------------------


@router.post(
    "/exec/events/{event_id}/tiers",
    response_model=EventDetailView,
    status_code=status.HTTP_201_CREATED,
)
async def create_tier(
    event_id: uuid.UUID,
    body: TierCreateRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """Tiers exist in the schema always (F-EVT-07). One tier just hides the selector."""
    await _require_event(session, event_id)
    tier_id = (
        await session.execute(
            text(
                "INSERT INTO ticket_tier (event_id, name, quantity, sort_order,"
                "                         excluded_currencies)"
                " VALUES (:event_id, :name, :quantity, :sort_order,"
                "         cast(:excluded AS currency[]))"
                " RETURNING id"
            ),
            {
                "event_id": event_id,
                "name": body.name,
                "quantity": body.quantity,
                "sort_order": body.sort_order,
                "excluded": [c.value for c in body.excluded_currencies],
            },
        )
    ).scalar_one()

    await write_audit(
        session,
        organizer,
        action="event.tier_created",
        entity_type="ticket_tier",
        entity_id=tier_id,
        after={"event_id": str(event_id), "name": body.name},
    )
    return await _detail_response(session, event_id)


@router.patch("/exec/tiers/{tier_id}", response_model=EventDetailView)
async def update_tier(
    tier_id: uuid.UUID,
    body: TierUpdateRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    event_id = await _tier_event(session, tier_id)
    changes = body.model_dump(exclude_unset=True)
    if changes:
        assignments = []
        params: dict[str, object] = {"id": tier_id}
        for field_name, value in changes.items():
            if field_name == "excluded_currencies":
                assignments.append("excluded_currencies = cast(:excluded AS currency[])")
                params["excluded"] = [c.value for c in body.excluded_currencies or []]
            else:
                assignments.append(f"{field_name} = :{field_name}")
                params[field_name] = value
        await session.execute(
            text(f"UPDATE ticket_tier SET {', '.join(assignments)} WHERE id = :id"), params
        )
        await write_audit(
            session,
            organizer,
            action="event.tier_updated",
            entity_type="ticket_tier",
            entity_id=tier_id,
            after={k: str(v) for k, v in changes.items()},
        )
    return await _detail_response(session, event_id)


@router.delete("/exec/tiers/{tier_id}", response_model=EventDetailView)
async def delete_tier(
    tier_id: uuid.UUID,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """Delete a tier. Refused once a ticket references it — that is the price a holder paid."""
    event_id = await _tier_event(session, tier_id)
    sold = (
        await session.execute(
            text("SELECT count(*) FROM ticket WHERE tier_id = :id"), {"id": tier_id}
        )
    ).scalar_one()
    if sold:
        raise HTTPException(
            status_code=409,
            detail=f"{sold} ticket(s) reference this tier — exclude its currencies instead",
        )
    await session.execute(text("DELETE FROM ticket_tier WHERE id = :id"), {"id": tier_id})
    await write_audit(
        session,
        organizer,
        action="event.tier_deleted",
        entity_type="ticket_tier",
        entity_id=tier_id,
        before={"event_id": str(event_id)},
    )
    return await _detail_response(session, event_id)


@router.put("/exec/tiers/{tier_id}/prices/{price_currency}", response_model=EventDetailView)
async def set_tier_price(
    tier_id: uuid.UUID,
    price_currency: Currency,
    body: PriceRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """Set one cell of the matrix. Hand-entered, per currency, with no derivation (§6.2).

    Editing a price after publish is allowed and audited (F-EVT-02). It changes what the
    *next* buyer is quoted and nothing else: issued tickets are never repriced, and an
    in-flight order keeps the amount it was quoted at checkout.
    """
    event_id = await _tier_event(session, tier_id)
    before = (
        await session.execute(
            text(
                "SELECT amount_minor FROM tier_price"
                " WHERE tier_id = :id AND currency = cast(:currency AS currency)"
            ),
            {"id": tier_id, "currency": price_currency.value},
        )
    ).scalar_one_or_none()

    await session.execute(
        text(
            "INSERT INTO tier_price (tier_id, currency, amount_minor)"
            " VALUES (:id, cast(:currency AS currency), :amount)"
            " ON CONFLICT (tier_id, currency) DO UPDATE SET amount_minor = EXCLUDED.amount_minor"
        ),
        {"id": tier_id, "currency": price_currency.value, "amount": body.amount_minor},
    )

    await write_audit(
        session,
        organizer,
        action="event.price_set",
        entity_type="tier_price",
        entity_id=tier_id,
        # Both sides carry the currency label. A bare number in an audit trail that spans
        # two currencies is not a record of anything (§6.2).
        before={"currency": price_currency.value, "amount_minor": before} if before else None,
        after={"currency": price_currency.value, "amount_minor": body.amount_minor},
    )
    return await _detail_response(session, event_id)


@router.delete("/exec/tiers/{tier_id}/prices/{price_currency}", response_model=EventDetailView)
async def clear_tier_price(
    tier_id: uuid.UUID,
    price_currency: Currency,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> EventDetailView:
    """Remove a cell. Refused while a ticket references it — constraint 8 depends on it."""
    event_id = await _tier_event(session, tier_id)
    held = (
        await session.execute(
            text(
                "SELECT count(*) FROM ticket"
                " WHERE tier_id = :id AND currency = cast(:currency AS currency)"
            ),
            {"id": tier_id, "currency": price_currency.value},
        )
    ).scalar_one()
    if held:
        raise HTTPException(
            status_code=409,
            detail=f"{held} ticket(s) are priced in {price_currency.value} at this tier",
        )
    await session.execute(
        text(
            "DELETE FROM tier_price WHERE tier_id = :id AND currency = cast(:currency AS currency)"
        ),
        {"id": tier_id, "currency": price_currency.value},
    )
    await write_audit(
        session,
        organizer,
        action="event.price_cleared",
        entity_type="tier_price",
        entity_id=tier_id,
        before={"currency": price_currency.value},
    )
    return await _detail_response(session, event_id)


async def _tier_event(session: AsyncSession, tier_id: uuid.UUID) -> uuid.UUID:
    event_id = (
        await session.execute(
            text("SELECT event_id FROM ticket_tier WHERE id = :id"), {"id": tier_id}
        )
    ).scalar_one_or_none()
    if event_id is None:
        raise HTTPException(status_code=404, detail="no such tier")
    return uuid.UUID(str(event_id))


async def _detail_response(session: AsyncSession, event_id: uuid.UUID) -> EventDetailView:
    """The exec-facing detail, blockers included — the editor's whole state in one reply."""
    row = await _require_event(session, event_id)
    tiers = await _load_tiers(session, event_id)
    blockers = await _blockers(
        session,
        event_id,
        [Currency(c) for c in row.accepted_currencies],
        tiers,
    )
    return _detail(row, tiers, blockers)
