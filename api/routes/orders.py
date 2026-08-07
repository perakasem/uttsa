"""Checkout (`F-PAY-01..04`, `F-GST-01..14`, `F-PRV-05`). Thin — auth, validation, delegation.

Everything of consequence lives in `api/orders.py`. What this module contributes is the
wire contract, and one property of that contract is load-bearing:

**No request model declares `gross`, `discount`, or `amount_due`.** A tampered payload is
not rejected by a check — the field does not exist, so there is nothing to tamper with.
`tests/test_rbac.py` enforces the convention that a `Request`-suffixed model declaring a
server-owned field is a bug.

The quote endpoint is a `POST` that changes nothing. That is deliberate: the holder list is
structured and belongs in a body rather than a query string. It still carries an
`Idempotency-Key`, because the middleware is global and its exemptions are exact paths — and
a replayed quote returning the same answer byte for byte is the correct outcome anyway.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api import orders, storage
from api.auth.dependencies import CurrentUser, require_active_member
from api.auth.roles import has_any
from api.config import Settings
from api.db.models import Member, OrderStatus, TicketStatus, User, UserRole
from api.db.session import session_dependency
from api.domain.errors import (
    CapacityExceeded,
    CurrencyUnavailable,
    EventNotBookable,
    HolderConflict,
    InsufficientPoints,
    PointsNotConfigured,
)
from api.domain.money import Currency, MoneySchema
from api.emails import templates

router = APIRouter(tags=["checkout"])

ActiveMember = Annotated[Member, Depends(require_active_member)]

# §10: "view payment proof" and the finance queue are Finance + Admin, never all Execs.
FINANCE = (UserRole.FINANCE_OFFICER, UserRole.ADMIN)

MAX_GUESTS = 32  # a sanity bound on the request body; the event's own cap is the real one


# --------------------------------------------------------------------------------------
# Wire models
# --------------------------------------------------------------------------------------


class HolderRequest(BaseModel):
    """One guest. **Both fields omitted means a bearer ticket** — the privacy-preferred
    default (`F-PRV-05`), which collects no third-party data at all."""

    model_config = ConfigDict(extra="forbid")

    email: str | None = None
    name: str | None = None


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tier_id: uuid.UUID
    currency: Currency
    guests: list[HolderRequest] = Field(default_factory=list, max_length=MAX_GUESTS)
    discount_code: str | None = None
    points: int = Field(default=0, ge=0)


class OrderRequest(QuoteRequest):
    """Everything in a quote, plus the two things that only matter when money is committed."""

    # F-PRV-05(a): the buyer affirms they have each named guest's permission. Required only
    # when a guest actually resolves to `unlinked` — a bearer order asks nothing of anyone.
    permission_affirmed: bool = False
    # Set when this order is redeeming a waitlist claim (F-EVT-05).
    waitlist_entry_id: uuid.UUID | None = None


class ProofUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Only the extension survives. The object key itself is minted server-side, so a
    # member cannot name a path outside their own order's folder.
    filename: str = Field(min_length=1, max_length=255)


class ProofUploadView(BaseModel):
    """Where to PUT the file, and the key to hand back once it lands."""

    object_key: str
    upload_url: str
    expires_in: int


class ProofRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The key returned by `/proof-upload`. **The route verifies it before delegating**:
    # `api/orders.py` still treats it as opaque, but the bytes never passed through this
    # process, so somebody has to ask Storage what actually landed.
    image_ref: str = Field(min_length=1)


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = None


class HolderView(BaseModel):
    """A resolved holder, as the buyer sees it before paying (`F-GST-02`)."""

    kind: orders.HolderKind
    label: str
    email: str | None
    # F-GST-04. Shown at checkout so "buying ten tickets earns one person's worth of
    # points" is visible before the money moves, not discovered afterwards.
    earns_points: bool


class QuoteView(BaseModel):
    gross: MoneySchema
    discount: MoneySchema
    amount_due: MoneySchema
    points_applied: int
    points_cap: MoneySchema | None
    discount_code: str | None
    ticket_count: int
    holders: list[HolderView]
    urgent: bool
    warnings: list[str]
    # True when any holder resolved `unlinked`, so the UI knows to ask for the affirmation.
    permission_required: bool


class TicketView(BaseModel):
    id: uuid.UUID
    kind: orders.HolderKind
    holder_name: str | None
    holder_email: str | None
    status: TicketStatus


class OrderView(BaseModel):
    id: uuid.UUID
    event_id: uuid.UUID
    event_title: str
    starts_at: datetime.datetime
    reference_code: str
    currency: Currency
    ticket_count: int
    gross: MoneySchema
    discount: MoneySchema
    amount_due: MoneySchema
    points_applied: int
    status: OrderStatus
    urgent: bool
    hold_expires_at: datetime.datetime | None
    created_at: datetime.datetime
    tickets: list[TicketView]
    # The instructions for **this order's currency** and no other (`F-PAY-04`). Null once
    # there is nothing left to pay.
    payment_instructions: str | None


# --------------------------------------------------------------------------------------
# Error translation
# --------------------------------------------------------------------------------------


def _as_http(exc: Exception) -> HTTPException:
    """Turn a domain refusal into the status a member's client can act on."""
    if isinstance(exc, orders.OrderNotFound):
        # F-EVT-09: an event this member may not see does not exist, as far as they know.
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, CapacityExceeded):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, HolderConflict):
        # 409, not 400: nothing about the request is malformed — someone got there first.
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, orders.IllegalTransition):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, EventNotBookable):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    # OrderError, CurrencyUnavailable, InsufficientPoints, PointsNotConfigured, and the
    # ValueError raised by the no-stacking rule are all "fix the request and retry".
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


_REFUSALS = (
    orders.OrderError,
    orders.OrderNotFound,
    orders.IllegalTransition,
    CapacityExceeded,
    CurrencyUnavailable,
    EventNotBookable,
    HolderConflict,
    InsufficientPoints,
    PointsNotConfigured,
    ValueError,
)


def _holder_inputs(guests: list[HolderRequest]) -> list[orders.HolderInput]:
    return [orders.HolderInput(email=g.email, name=g.name) for g in guests]


def _quote_view(priced: orders.PricedOrder) -> QuoteView:
    quote = priced.quote
    return QuoteView(
        gross=MoneySchema.from_money(quote.gross),
        discount=MoneySchema.from_money(quote.discount),
        amount_due=MoneySchema.from_money(quote.amount_due),
        points_applied=quote.points_applied,
        points_cap=(
            MoneySchema.from_money(quote.points_cap) if quote.points_cap is not None else None
        ),
        discount_code=quote.code,
        ticket_count=len(priced.holders),
        holders=[
            HolderView(
                kind=h.kind,
                label=h.label,
                email=h.spec.email,
                earns_points=h.earns_points,
            )
            for h in priced.holders
        ],
        urgent=priced.urgent,
        warnings=priced.warnings,
        permission_required=any(h.kind is orders.HolderKind.UNLINKED for h in priced.holders),
    )


# --------------------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------------------


@router.post("/events/{event_id}/quote", response_model=QuoteView)
async def quote_order(
    event_id: uuid.UUID,
    body: QuoteRequest,
    user: CurrentUser,
    member: ActiveMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> QuoteView:
    """What would this order cost, and who would earn points? (`F-PAY-02/03`, `F-GST-02`)

    Changes nothing. Every refusal a member can hit at registration is raised here first,
    so an error never has to un-hold seats that were already taken.
    """
    try:
        event = await orders.load_event(session, event_id, user)
        priced = await orders.price_order(
            session,
            buyer=user,
            event=event,
            tier_id=body.tier_id,
            currency=body.currency,
            guests=_holder_inputs(body.guests),
            code=body.discount_code,
            points_requested=body.points,
        )
    except _REFUSALS as exc:
        raise _as_http(exc) from exc
    return _quote_view(priced)


@router.post("/events/{event_id}/orders", response_model=OrderView, status_code=201)
async def create_order(
    event_id: uuid.UUID,
    body: OrderRequest,
    user: CurrentUser,
    member: ActiveMember,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> OrderView:
    """Register: price the order server-side, hold `ticket_count` seats, issue a reference.

    `F-EVT-09` gates who may **register**, and `require_active_member` is the other half:
    an expired member reaches a read-only portal, not a checkout.
    """
    settings: Settings = request.app.state.settings
    try:
        event = await orders.load_event(session, event_id, user)
        created = await orders.create_order(
            session,
            buyer=user,
            event=event,
            tier_id=body.tier_id,
            currency=body.currency,
            guests=_holder_inputs(body.guests),
            code=body.discount_code,
            points_requested=body.points,
            permission_affirmed=body.permission_affirmed,
            waitlist_entry_id=body.waitlist_entry_id,
            # A zero-due order confirms inline and its tickets are issued for real.
            ticket_token_secret=settings.ticket_token_secret,
        )
    except _REFUSALS as exc:
        raise _as_http(exc) from exc

    view = await _order_view(session, created.order_id, user)

    if created.status is OrderStatus.AWAITING_PAYMENT:
        # A registration with no payment instructions is a member holding a reference code
        # and nowhere to send it. Surfacing the gap beats sending a blank section.
        instructions = view.payment_instructions or (
            f"Payment instructions for {body.currency.value} have not been set up yet — "
            "an exec will be in touch."
        )
        await request.app.state.email_sender.send(
            templates.registration_received(
                to=user.email,
                name=user.name_en,
                event_title=event.title_en,
                reference_code=created.reference_code,
                amount_due=created.priced.quote.amount_due,
                payment_instructions=instructions,
                hold_expires_at=created.hold_expires_at or datetime.datetime.now(datetime.UTC),
                privacy_notice_url=settings.privacy_notice_url,
                warning=created.priced.warnings[0] if created.priced.warnings else None,
            )
        )
    return view


@router.get("/me/orders", response_model=list[OrderView])
async def list_my_orders(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> list[OrderView]:
    """The buyer's own orders, newest first."""
    ids = (
        await session.execute(
            text('SELECT id FROM "order" WHERE member_id = :member ORDER BY created_at DESC'),
            {"member": user.id},
        )
    ).scalars()
    return [await _order_view(session, order_id, user) for order_id in ids]


@router.get("/orders/{order_id}", response_model=OrderView)
async def get_order(
    order_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> OrderView:
    """One order. The buyer, or a finance officer / admin working the queue."""
    try:
        return await _order_view(session, order_id, user)
    except orders.OrderNotFound as exc:
        raise _as_http(exc) from exc


@router.post("/orders/{order_id}/proof-upload", response_model=ProofUploadView)
async def proof_upload_target(
    order_id: uuid.UUID,
    body: ProofUploadRequest,
    user: CurrentUser,
    member: ActiveMember,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ProofUploadView:
    """A short-lived URL the browser PUTs one screenshot to (`F-PAY-11`).

    The image bytes never reach this process: the browser uploads straight to the private
    bucket, then posts the returned key to `/proof`. The URL authorizes one write at one
    path, so it cannot be replayed against another order's folder.
    """
    settings: Settings = request.app.state.settings
    await _assert_buyer(session, order_id, user)
    try:
        key = storage.object_key_for(order_id, body.filename)
        target = await storage.create_upload_url(settings, key)
    except storage.ProofRejected as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"proof storage: {exc}"
        ) from exc
    return ProofUploadView(
        object_key=target.object_key,
        upload_url=target.upload_url,
        expires_in=target.expires_in,
    )


@router.post("/orders/{order_id}/proof", response_model=OrderView)
async def submit_proof(
    order_id: uuid.UUID,
    body: ProofRequest,
    user: CurrentUser,
    member: ActiveMember,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> OrderView:
    """`F-PAY-04`: the member paid off-platform. The hold becomes indefinite.

    The object is checked here, before delegating. Without it a member could claim a proof
    they never uploaded and park an order in the finance queue indefinitely — the direct
    upload means this process saw none of the bytes, so it has to ask.
    """
    settings: Settings = request.app.state.settings
    await _assert_buyer(session, order_id, user)
    try:
        await storage.assert_proof_of(settings, order_id, body.image_ref)
    except storage.ProofRejected as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"proof storage: {exc}"
        ) from exc

    try:
        await orders.submit_proof(session, order_id=order_id, image_ref=body.image_ref, actor=user)
    except _REFUSALS as exc:
        raise _as_http(exc) from exc
    return await _order_view(session, order_id, user)


@router.post("/orders/{order_id}/cancel", response_model=OrderView)
async def cancel_order(
    order_id: uuid.UUID,
    body: CancelRequest,
    user: CurrentUser,
    member: ActiveMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> OrderView:
    """Buyer self-cancel before confirmation. Releases the seats, gives the code use back.

    Refunds, the pre-event cutoff, and reversing points are `F-PAY-10` (chunk 5). None of
    them apply here: an unconfirmed order has taken no money and spent no points.
    """
    await _assert_buyer(session, order_id, user)
    try:
        await orders.cancel_order(session, order_id=order_id, actor=user, reason=body.reason)
    except _REFUSALS as exc:
        raise _as_http(exc) from exc
    return await _order_view(session, order_id, user)


# --------------------------------------------------------------------------------------
# Reading an order back
# --------------------------------------------------------------------------------------


async def _assert_buyer(session: AsyncSession, order_id: uuid.UUID, user: User) -> None:
    """Only the buyer may act on their own order. Finance may read, never act as them."""
    owner = (
        await session.execute(
            text('SELECT member_id FROM "order" WHERE id = :id'), {"id": order_id}
        )
    ).scalar_one_or_none()
    if owner is None or owner != user.id:
        # Not 403: an order that is not yours is an order you have no business knowing about.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such order")


async def _order_view(session: AsyncSession, order_id: uuid.UUID, user: User) -> OrderView:
    row = (
        await session.execute(
            text(
                "SELECT o.id, o.member_id, o.currency::text AS currency, o.ticket_count,"
                "       o.gross_minor, o.discount_minor, o.amount_due_minor, o.points_applied,"
                "       o.status::text AS status, o.reference_code, o.hold_expires_at,"
                "       o.urgent, o.created_at"
                '  FROM "order" o WHERE o.id = :id'
            ),
            {"id": order_id},
        )
    ).one_or_none()
    if row is None:
        raise orders.OrderNotFound("no such order")

    if row.member_id != user.id and not has_any(user.roles, FINANCE):
        raise orders.OrderNotFound("no such order")

    tickets = (
        await session.execute(
            text(
                "SELECT t.id, t.holder_user_id, t.holder_email, t.holder_name,"
                "       t.status::text AS status, e.id AS event_id, e.title_en, e.starts_at"
                "  FROM ticket t JOIN event e ON e.id = t.event_id"
                " WHERE t.order_id = :id ORDER BY t.holder_user_id NULLS LAST, t.id"
            ),
            {"id": order_id},
        )
    ).all()
    if not tickets:
        # The order's event is reached through its tickets, and a ticket row exists from
        # hold time (F-GST-10) — so this is unreachable rather than merely unlikely.
        raise orders.OrderNotFound("order has no tickets")

    currency = Currency(row.currency)
    status_value = OrderStatus(row.status)
    instructions = (
        await orders.payment_instructions(session, currency)
        if status_value is OrderStatus.AWAITING_PAYMENT
        else None
    )

    return OrderView(
        id=row.id,
        event_id=tickets[0].event_id,
        event_title=tickets[0].title_en,
        starts_at=tickets[0].starts_at,
        reference_code=row.reference_code,
        currency=currency,
        ticket_count=row.ticket_count,
        gross=MoneySchema(minor=row.gross_minor, currency=currency),
        discount=MoneySchema(minor=row.discount_minor, currency=currency),
        amount_due=MoneySchema(minor=row.amount_due_minor, currency=currency),
        points_applied=row.points_applied,
        status=status_value,
        urgent=row.urgent,
        hold_expires_at=row.hold_expires_at,
        created_at=row.created_at,
        tickets=[
            TicketView(
                id=t.id,
                kind=_kind_of(t.holder_user_id, t.holder_email),
                holder_name=t.holder_name,
                holder_email=t.holder_email,
                status=TicketStatus(t.status),
            )
            for t in tickets
        ],
        payment_instructions=instructions,
    )


def _kind_of(holder_user_id: uuid.UUID | None, holder_email: str | None) -> orders.HolderKind:
    """The three kinds, read back off the row (`F-GST` table). Both set, one set, neither."""
    if holder_user_id is not None:
        return orders.HolderKind.LINKED
    if holder_email is not None:
        return orders.HolderKind.UNLINKED
    return orders.HolderKind.BEARER
