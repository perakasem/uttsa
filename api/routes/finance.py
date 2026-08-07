"""The finance verification queue (`F-PAY-05`, `F-PAY-06`, `F-PAY-11`, `F-AUD-01`).

Thin, like every route module: authorize, validate, delegate to `api/orders.py`, send the
mail. Three things about it are load-bearing and are not obvious from the endpoint list.

**Finance and Admin, never all Execs** (PRD §10). `has_any([exec], [finance_officer])` is
False and `tests/test_rbac.py` keeps it that way, so the dependency names both roles
explicitly. An exec who can approve memberships still cannot confirm money or open a proof
image — that separation is the control, not an accident of who happens to hold which role.

**The queue sorts by event start, ascending.** Not by submission time: the event tomorrow
outranks the order submitted first. There is no `order.event_id` to sort on — chunk 4's
migration explains why the duplicate column would be exactly the one finance sorts by — so
the key comes from a join through `ticket.event_id`, always available because a ticket row
exists from hold time (`F-GST-10`).

**These handlers commit before they send.** `create_order` sends inside the request
transaction, which is tolerable for a "we got your registration" note. It is not tolerable
here: a holder told their ticket is ready, by a transaction that then rolls back, is
holding a message about a ticket that does not exist. `session_dependency` commits again
afterwards and finds nothing to do.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api import jobs, orders, storage
from api.audit import Actor, write_audit
from api.auth.dependencies import require_roles
from api.config import Settings
from api.db.models import User, UserRole
from api.db.session import session_dependency
from api.domain.money import Currency, Money, MoneySchema
from api.emails import templates

router = APIRouter(tags=["finance"])

# §10: the queue and "view payment proof" are Finance + Admin. Named explicitly because
# neither exec nor admin subsumes finance_officer — roles are a set, not a ladder.
FinanceOfficer = Annotated[User, Depends(require_roles(UserRole.FINANCE_OFFICER, UserRole.ADMIN))]

MAX_BATCH = 100


# --------------------------------------------------------------------------------------
# Wire models
#
# No request model names an officer, an amount, or a status. The officer is the
# authenticated caller and the amount is recomputed from the order — `tests/test_rbac.py`
# walks the AST to keep server-owned fields off request bodies entirely.
# --------------------------------------------------------------------------------------


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # What the officer matched the payment against in the bank. Optional because the
    # officer may be looking at a statement line with no useful identifier of its own.
    bank_reference: str | None = Field(default=None, max_length=200)


class ReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Required and non-blank: a member told only "rejected" cannot tell a mistyped
    # reference code from a transfer that never left their bank.
    reason: str = Field(min_length=1, max_length=1000)


class BatchConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_BATCH)
    bank_reference: str | None = Field(default=None, max_length=200)


class BatchResult(BaseModel):
    order_id: uuid.UUID
    ok: bool
    error: str | None = None


class BatchConfirmResponse(BaseModel):
    results: list[BatchResult]


class HolderView(BaseModel):
    """Who the seats are for. `name` and `email` are null for a bearer ticket."""

    ticket_id: uuid.UUID
    name: str | None
    email: str | None
    linked: bool


class QueueEntry(BaseModel):
    order_id: uuid.UUID
    reference_code: str
    buyer_name: str
    buyer_email: str
    event_id: uuid.UUID
    event_title: str
    starts_at: datetime.datetime
    amount_due: MoneySchema
    ticket_count: int
    points_applied: int
    submitted_at: datetime.datetime | None
    waiting_hours: int
    urgent: bool
    has_proof: bool
    holders: list[HolderView]


class ProofUrlView(BaseModel):
    """A signed URL and how long it lives. Never the object key — that is ours."""

    url: str
    expires_in: int


class DecisionView(BaseModel):
    order_id: uuid.UUID
    status: str
    reference_code: str
    # Only set by confirm. A rejection releases seats and issues nothing.
    tickets_issued: int = 0
    seats_released: int = 0


# --------------------------------------------------------------------------------------
# The queue (F-PAY-06)
# --------------------------------------------------------------------------------------


@router.get("/finance/verifications", response_model=list[QueueEntry])
async def verification_queue(
    officer: FinanceOfficer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    event_id: uuid.UUID | None = None,
    currency: Currency | None = None,
    urgent: bool | None = None,
    min_age_hours: int = Query(default=0, ge=0),
) -> list[QueueEntry]:
    """Everything waiting on a decision, soonest event first.

    Filterable by event, currency, age and urgency (`F-PAY-06`). Every optional filter
    casts **both sides** — a bare `:param IS NULL` in `text()` gives asyncpg nothing to
    infer a type from and raises `AmbiguousParameterError`, which reads like a driver bug
    and is a missing annotation.
    """
    rows = (
        await session.execute(
            text(
                "SELECT o.id, o.reference_code, o.currency::text AS currency,"
                "       o.amount_due_minor, o.ticket_count, o.points_applied, o.urgent,"
                "       u.name_en AS buyer_name, u.email AS buyer_email,"
                "       e.id AS event_id, e.title_en, e.starts_at,"
                "       p.uploaded_at AS submitted_at,"
                "       extract(epoch FROM now() - coalesce(p.uploaded_at, o.created_at))"
                "         / 3600 AS waiting_hours"
                '  FROM "order" o'
                "  JOIN users u ON u.id = o.member_id"
                # The event is reached through the tickets. LATERAL rather than a plain
                # join so an order's several tickets cannot multiply its queue row.
                "  JOIN LATERAL ("
                "        SELECT event_id FROM ticket WHERE order_id = o.id LIMIT 1"
                "  ) t ON true"
                "  JOIN event e ON e.id = t.event_id"
                # The latest proof. An order may carry several once an officer has asked
                # for a better one (F-PAY-06).
                "  LEFT JOIN LATERAL ("
                "        SELECT uploaded_at FROM payment_proof"
                "         WHERE order_id = o.id ORDER BY uploaded_at DESC LIMIT 1"
                "  ) p ON true"
                " WHERE o.status = 'pending_verification'"
                "   AND (cast(:event_id AS uuid) IS NULL OR e.id = cast(:event_id AS uuid))"
                "   AND (cast(:currency AS text) IS NULL"
                "        OR o.currency = cast(:currency AS currency))"
                "   AND (cast(:urgent AS boolean) IS NULL"
                "        OR o.urgent = cast(:urgent AS boolean))"
                "   AND coalesce(p.uploaded_at, o.created_at)"
                "       <= now() - make_interval(hours => :min_age_hours)"
                # The sort F-PAY-06 names. created_at breaks ties so the order is stable
                # across two calls, which a batch-confirm checkbox list depends on.
                " ORDER BY e.starts_at ASC, o.created_at ASC"
            ),
            {
                "event_id": event_id,
                "currency": currency.value if currency else None,
                "urgent": urgent,
                "min_age_hours": min_age_hours,
            },
        )
    ).all()

    holders = await _holders_for(session, [row.id for row in rows])
    return [
        QueueEntry(
            order_id=row.id,
            reference_code=row.reference_code,
            buyer_name=row.buyer_name,
            buyer_email=row.buyer_email,
            event_id=row.event_id,
            event_title=row.title_en,
            starts_at=row.starts_at,
            amount_due=MoneySchema.from_money(Money(row.amount_due_minor, Currency(row.currency))),
            ticket_count=row.ticket_count,
            points_applied=row.points_applied,
            submitted_at=row.submitted_at,
            waiting_hours=int(row.waiting_hours),
            urgent=row.urgent,
            has_proof=row.submitted_at is not None,
            holders=holders.get(row.id, []),
        )
        for row in rows
    ]


async def _holders_for(
    session: AsyncSession, order_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[HolderView]]:
    """Holders for the whole page in one query, rather than one per row."""
    if not order_ids:
        return {}
    rows = (
        await session.execute(
            text(
                "SELECT order_id, id, holder_user_id, holder_email, holder_name"
                "  FROM ticket WHERE order_id = ANY(:ids) AND status <> 'voided'"
                " ORDER BY holder_user_id NULLS LAST, id"
            ),
            {"ids": order_ids},
        )
    ).all()
    grouped: dict[uuid.UUID, list[HolderView]] = {}
    for row in rows:
        grouped.setdefault(row.order_id, []).append(
            HolderView(
                ticket_id=row.id,
                name=row.holder_name,
                email=row.holder_email,
                linked=row.holder_user_id is not None,
            )
        )
    return grouped


# --------------------------------------------------------------------------------------
# The proof image (F-PAY-11)
# --------------------------------------------------------------------------------------


@router.get("/finance/verifications/{order_id}/proof", response_model=ProofUrlView)
async def proof_url(
    order_id: uuid.UUID,
    officer: FinanceOfficer,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ProofUrlView:
    """A signed URL for the latest proof, good for at most 60 seconds.

    **Audited.** §10 lists viewing a payment proof as a sensitive action, and it is the one
    place a privileged human reads a member's bank screenshot. A read that leaves no trace
    is a read nobody can be asked about.

    Minted per request, never cached: the URL dies within the minute, and a queue page that
    pre-fetched thirty of them would have thirty dead links by the time an officer clicked.
    """
    settings: Settings = request.app.state.settings
    image_ref = (
        await session.execute(
            text(
                "SELECT image_ref FROM payment_proof WHERE order_id = :id"
                " ORDER BY uploaded_at DESC LIMIT 1"
            ),
            {"id": order_id},
        )
    ).scalar_one_or_none()
    if image_ref is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="no proof has been uploaded"
        )

    try:
        url = await storage.create_signed_url(settings, image_ref)
    except storage.StorageError as exc:
        # 502, never a 200 with a null URL. An officer shown a blank panel reads it as
        # "the member uploaded nothing" and rejects an order that was paid.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"proof storage: {exc}"
        ) from exc

    await write_audit(
        session,
        officer,
        action="payment_proof.viewed",
        entity_type="order",
        entity_id=order_id,
        after={"ttl_seconds": settings.proof_url_ttl_seconds},
    )
    return ProofUrlView(url=url, expires_in=settings.proof_url_ttl_seconds)


# --------------------------------------------------------------------------------------
# Decisions (F-PAY-05)
# --------------------------------------------------------------------------------------


@router.post("/finance/verifications/{order_id}/confirm", response_model=DecisionView)
async def confirm(
    order_id: uuid.UUID,
    body: ConfirmRequest,
    officer: FinanceOfficer,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DecisionView:
    """Confirm against the bank: deduct points, issue every ticket, email every holder."""
    settings: Settings = request.app.state.settings
    try:
        confirmed = await orders.confirm_order(
            session,
            order_id=order_id,
            actor=Actor.from_user(officer),
            ticket_token_secret=settings.ticket_token_secret,
            officer_id=officer.id,
            bank_reference=body.bank_reference,
        )
    except _REFUSALS as exc:
        raise _as_http(exc) from exc

    await session.commit()
    await _send_confirmation(request, settings, confirmed)
    return DecisionView(
        order_id=order_id,
        status="payment_confirmed",
        reference_code=confirmed.reference_code,
        tickets_issued=len(confirmed.tickets),
    )


@router.post("/finance/verifications/{order_id}/reject", response_model=DecisionView)
async def reject(
    order_id: uuid.UUID,
    body: ReasonRequest,
    officer: FinanceOfficer,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DecisionView:
    """Reject with a reason: release the seats, tell the buyer, promote the waitlist."""
    settings: Settings = request.app.state.settings
    try:
        rejected = await orders.reject_order(
            session,
            order_id=order_id,
            actor=Actor.from_user(officer),
            reason=body.reason,
        )
    except _REFUSALS as exc:
        raise _as_http(exc) from exc

    sender = request.app.state.email_sender
    await sender.send(
        templates.payment_rejected(
            to=rejected.buyer.email,
            name=rejected.buyer.name,
            event_title=await _event_title(session, rejected.event_id),
            reference_code=rejected.reference_code,
            reason=rejected.reason,
            privacy_notice_url=settings.privacy_notice_url,
        )
    )

    # The seats are back in the pool, so the next person in the queue gets offered one.
    # Inside the same transaction as the release: a seat freed that nobody is told about
    # is the failure mode CLAUDE.md warns of for split jobs.
    if rejected.event_id is not None:
        await jobs.promote_one_event(
            session, sender, settings, Actor.from_user(officer), rejected.event_id
        )

    return DecisionView(
        order_id=order_id,
        status="rejected",
        reference_code=rejected.reference_code,
        seats_released=rejected.seats_released,
    )


@router.post("/finance/verifications/{order_id}/request-proof", response_model=DecisionView)
async def request_proof(
    order_id: uuid.UUID,
    body: ReasonRequest,
    officer: FinanceOfficer,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DecisionView:
    """Ask for a clearer screenshot. **Changes nothing about the order.**

    The status stays `pending_verification` and the seats stay held indefinitely. The
    member has paid, or believes they have; taking their seats away while asking them a
    question is the wrong answer.
    """
    settings: Settings = request.app.state.settings
    try:
        requested = await orders.request_new_proof(
            session,
            order_id=order_id,
            actor=Actor.from_user(officer),
            reason=body.reason,
        )
    except _REFUSALS as exc:
        raise _as_http(exc) from exc

    await request.app.state.email_sender.send(
        templates.proof_requested(
            to=requested.buyer.email,
            name=requested.buyer.name,
            event_title=await _event_title_of_order(session, order_id),
            reference_code=requested.reference_code,
            reason=requested.reason,
            upload_url=f"{settings.web_base_url.rstrip('/')}/portal/orders/{order_id}",
            privacy_notice_url=settings.privacy_notice_url,
        )
    )
    return DecisionView(
        order_id=order_id,
        status="pending_verification",
        reference_code=requested.reference_code,
    )


@router.post("/finance/verifications/confirm", response_model=BatchConfirmResponse)
async def batch_confirm(
    body: BatchConfirmRequest,
    officer: FinanceOfficer,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> BatchConfirmResponse:
    """Batch confirm (`F-PAY-06`).

    Each order gets its own savepoint, for the same reason batch approve does: one
    already-decided row in a batch of twenty must not roll back the other nineteen, or the
    officer has no way to tell which of their clicks took effect.

    Mail goes out **after** the commit, and only for the orders that actually landed. An
    order whose savepoint rolled back has issued no tickets, and nobody is told otherwise.
    """
    settings: Settings = request.app.state.settings
    results: list[BatchResult] = []
    confirmed: list[orders.ConfirmedOrder] = []

    for order_id in body.order_ids:
        savepoint = await session.begin_nested()
        try:
            outcome = await orders.confirm_order(
                session,
                order_id=order_id,
                actor=Actor.from_user(officer),
                ticket_token_secret=settings.ticket_token_secret,
                officer_id=officer.id,
                bank_reference=body.bank_reference,
            )
        except _REFUSALS as exc:
            await savepoint.rollback()
            results.append(BatchResult(order_id=order_id, ok=False, error=str(exc)))
        else:
            await savepoint.commit()
            confirmed.append(outcome)
            results.append(BatchResult(order_id=order_id, ok=True))

    await session.commit()
    for outcome in confirmed:
        await _send_confirmation(request, settings, outcome)
    return BatchConfirmResponse(results=results)


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


async def _send_confirmation(
    request: Request, settings: Settings, confirmed: orders.ConfirmedOrder
) -> None:
    """One mail per holder plus one receipt for the buyer (`F-TKT-01`, `F-PAY-05`).

    A bearer ticket has no holder and therefore no address. It is **not** sent to the
    buyer's inbox as a second message — that pass is shown from the buyer's own portal
    (`F-GST-14`), and addressing it to them would be inventing a holder the order does not
    have.
    """
    sender = request.app.state.email_sender
    for ticket in confirmed.tickets:
        if ticket.is_bearer:
            continue
        assert ticket.holder_email is not None  # is_bearer is exactly this check
        await sender.send(
            templates.payment_confirmed_holder(
                to=ticket.holder_email,
                name=ticket.holder_name,
                event_title=ticket.event_title,
                starts_at=ticket.starts_at,
                ticket_url=f"{settings.web_base_url.rstrip('/')}/tickets/{ticket.qr_token}",
                privacy_notice_url=settings.privacy_notice_url,
            )
        )

    first = confirmed.tickets[0] if confirmed.tickets else None
    await sender.send(
        templates.payment_confirmed_buyer(
            to=confirmed.buyer.email,
            name=confirmed.buyer.name,
            event_title=first.event_title if first else "your event",
            reference_code=confirmed.reference_code,
            amount_paid=confirmed.amount_due,
            ticket_count=len(confirmed.tickets),
            points_deducted=confirmed.points_deducted,
            privacy_notice_url=settings.privacy_notice_url,
        )
    )


async def _event_title(session: AsyncSession, event_id: uuid.UUID | None) -> str:
    if event_id is None:
        return "your event"
    title = (
        await session.execute(text("SELECT title_en FROM event WHERE id = :id"), {"id": event_id})
    ).scalar_one_or_none()
    return str(title) if title else "your event"


async def _event_title_of_order(session: AsyncSession, order_id: uuid.UUID) -> str:
    title = (
        await session.execute(
            text(
                "SELECT e.title_en FROM ticket t JOIN event e ON e.id = t.event_id"
                " WHERE t.order_id = :id LIMIT 1"
            ),
            {"id": order_id},
        )
    ).scalar_one_or_none()
    return str(title) if title else "your event"


_REFUSALS = (orders.OrderError, orders.OrderNotFound, orders.IllegalTransition, ValueError)


def _as_http(exc: Exception) -> HTTPException:
    if isinstance(exc, orders.OrderNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, orders.IllegalTransition):
        # 409: nothing about the request is malformed — the order has already been decided.
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
