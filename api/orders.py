"""Checkout — orders, holder resolution, and the order state machine (`F-PAY`, `F-GST`).

The service layer between the thin routes in `api/routes/orders.py` and the two primitives
this chunk did not have to build: `holds.reserve_seats` (the only place seats are taken)
and `pricing.quote` (the only place money is computed).

Four rules are the reason this file exists rather than the logic living in a route:

*The server prices the order, and re-prices it before every transition.* No endpoint accepts
a `gross`, a `discount`, or an `amount_due`. A client that sends one is not rejected so much
as ignored — the field does not exist on any request model, so there is nothing to reject.

*Resolution is previewed at checkout and authoritative at issuance* (`F-GST-02`). Both use
`resolve_holders`, so what the buyer is shown and what is written cannot drift apart.

*Bearer is a real holder kind, not a missing one.* A buyer's spare tickets have no holder,
no email, and no points, and that is the privacy-preferred path (`F-PRV-05`). Assigning them
the buyer's own address violates index 9b, and is the mistake this module's error messages
are written to head off.

*A confirmation has one writer.* `confirm_order` is called by the zero-due path here and by
the finance queue in `api/routes/orders.py`. Points are deducted inside it and nowhere else,
which is what makes "points are deducted on finance confirmation, never at checkout"
checkable. Ticket QRs are minted there too, for the same reason: a token that exists without
an `issued` row is a door that disagrees with the books.

*The finance writers return, they do not send.* `confirm_order`, `reject_order` and
`request_new_proof` each end in an email, and an email cannot be rolled back. They hand the
caller everything the message needs and let it send after the commit.
"""

from __future__ import annotations

import datetime
import enum
import secrets
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api import holds, points
from api.audit import Actor, write_audit
from api.db.models import (
    DiscountType,
    EventStatus,
    EventVisibility,
    OrderKind,
    OrderStatus,
    PaymentDecision,
    TicketStatus,
    User,
    WaitlistStatus,
)
from api.domain import discounts, pricing, ticket_token
from api.domain.discounts import CodeSpec, normalize
from api.domain.errors import CurrencyUnavailable
from api.domain.events import may_see
from api.domain.money import Currency, Money
from api.holds import HolderSpec

# F-EVT-04: an `awaiting_payment` order holds its seats for 24h. A `pending_verification`
# one holds them indefinitely, which is expressed as a null `hold_expires_at`.
HOLD_HOURS = 24

# F-PAY-09: an order for an event starting within this window is escalated in the finance
# queue; within HOLD_WARNING_HOURS the member is warned at checkout instead.
URGENT_HOURS = 48
HOLD_WARNING_HOURS = 12

# Crockford-style: no I, O, 0 or 1. A member retypes this into a bank memo from a phone
# screen, and the pairs that collide there are the ones worth removing.
_REFERENCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_REFERENCE_LENGTH = 8
_REFERENCE_ATTEMPTS = 5


class OrderError(Exception):
    """A checkout refusal a member can act on. Routes render these as 400."""


class OrderNotFound(Exception):
    """No such order, or none this caller may see."""


class IllegalTransition(Exception):
    """The order state machine forbids this move (`F-PAY-05` acceptance criteria)."""

    def __init__(self, current: OrderStatus, attempted: OrderStatus) -> None:
        super().__init__(f"an order cannot go from {current.value} to {attempted.value}")
        self.current = current
        self.attempted = attempted


# The order state machine. `draft` is deliberately absent — it is an *event* status and
# reusing the name here would make two different lifecycles read alike (PRD §F-PAY).
TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.AWAITING_PAYMENT: frozenset(
        {
            OrderStatus.PENDING_VERIFICATION,  # proof uploaded (F-PAY-04)
            OrderStatus.PAYMENT_CONFIRMED,  # amount_due == 0, skips payment entirely
            OrderStatus.CANCELLED,  # buyer self-cancel
            OrderStatus.EXPIRED,  # the 24h hold lapsed (api/jobs.py)
        }
    ),
    OrderStatus.PENDING_VERIFICATION: frozenset(
        {
            OrderStatus.PAYMENT_CONFIRMED,  # finance confirms (chunk 5)
            OrderStatus.REJECTED,  # finance rejects (chunk 5)
            OrderStatus.CANCELLED,
        }
    ),
    OrderStatus.PAYMENT_CONFIRMED: frozenset({OrderStatus.ISSUED, OrderStatus.CANCELLED}),
    OrderStatus.ISSUED: frozenset(
        {OrderStatus.CHECKED_IN, OrderStatus.CANCELLED, OrderStatus.VOIDED}
    ),
    OrderStatus.CHECKED_IN: frozenset({OrderStatus.VOIDED}),
    # Terminal.
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.VOIDED: frozenset(),
    OrderStatus.EXPIRED: frozenset(),
    OrderStatus.REJECTED: frozenset(),
}


def assert_transition(current: OrderStatus, attempted: OrderStatus) -> None:
    """Raise unless the state machine permits this move. Every illegal edge has a test."""
    if attempted not in TRANSITIONS[current]:
        raise IllegalTransition(current, attempted)


# --------------------------------------------------------------------------------------
# Holder resolution (F-GST-01, F-GST-02)
# --------------------------------------------------------------------------------------


class HolderKind(str, enum.Enum):
    LINKED = "linked"
    UNLINKED = "unlinked"
    BEARER = "bearer"


@dataclass(frozen=True)
class HolderInput:
    """What the buyer typed for one guest. Both fields absent means a bearer ticket."""

    email: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class ResolvedHolder:
    """One holder, resolved. Drives both the checkout preview and the ticket rows."""

    kind: HolderKind
    spec: HolderSpec
    label: str
    # F-GST-04: only a linked holder earns anything. The buyer sees this before paying.
    earns_points: bool


@dataclass(frozen=True)
class EventRow:
    """The event fields checkout needs, read once."""

    id: uuid.UUID
    title_en: str
    starts_at: datetime.datetime
    status: EventStatus
    visibility: EventVisibility
    accepted_currencies: tuple[Currency, ...]
    allow_unlinked_guests: bool
    max_guests_per_order: int
    max_points_redeem_pct: Decimal


async def load_event(session: AsyncSession, event_id: uuid.UUID, user: User) -> EventRow:
    """The event, or `OrderNotFound` if this caller may not see it.

    `F-EVT-09`: a member asking about an `exec_only` event gets the same answer as one
    asking about an event that does not exist. Not 403 — a 403 discloses that there is an
    exec dinner they were not invited to.
    """
    row = (
        await session.execute(
            text(
                "SELECT id, title_en, starts_at, status::text AS status,"
                "       visibility::text AS visibility, accepted_currencies::text[] AS currencies,"
                "       allow_unlinked_guests, max_guests_per_order, max_points_redeem_pct"
                "  FROM event WHERE id = :id"
            ),
            {"id": event_id},
        )
    ).one_or_none()
    if row is None:
        raise OrderNotFound("no such event")

    status = EventStatus(row.status)
    visibility = EventVisibility(row.visibility)
    if not may_see(user.roles, visibility, status):
        raise OrderNotFound("no such event")

    return EventRow(
        id=row.id,
        title_en=row.title_en,
        starts_at=row.starts_at,
        status=status,
        visibility=visibility,
        accepted_currencies=tuple(Currency(c) for c in row.currencies),
        allow_unlinked_guests=row.allow_unlinked_guests,
        max_guests_per_order=row.max_guests_per_order,
        max_points_redeem_pct=Decimal(str(row.max_points_redeem_pct)),
    )


async def resolve_holders(
    session: AsyncSession,
    *,
    buyer: User,
    event: EventRow,
    guests: list[HolderInput],
) -> list[ResolvedHolder]:
    """Who each ticket is for (`F-GST-01`, `F-GST-02`). Ticket 1 is always the buyer.

    Resolution is by email against active members, case-insensitively. It runs at checkout
    to show the buyer which guests will earn points, and again at issuance, where it is
    authoritative — a guest who joins UTTSA between the two gets their points.
    """
    if len(guests) > event.max_guests_per_order:
        raise OrderError(
            f"this event allows {event.max_guests_per_order} guest"
            f"{'s' if event.max_guests_per_order != 1 else ''} per order, "
            f"and you named {len(guests)}"
        )

    resolved: list[ResolvedHolder] = [
        ResolvedHolder(
            kind=HolderKind.LINKED,
            spec=HolderSpec.linked(buyer.id, buyer.email, buyer.name_en),
            label=buyer.name_en,
            earns_points=True,
        )
    ]

    seen: set[str] = {buyer.email.lower()}
    for index, guest in enumerate(guests, start=2):
        email = (guest.email or "").strip()
        name = (guest.name or "").strip()

        if not email:
            if name:
                # A name with no email cannot be delivered to and cannot be resolved. The
                # buyer meant a bearer ticket and typed a note on it; say so rather than
                # silently discarding what they wrote.
                raise OrderError(
                    f"guest {index} has a name but no email. Leave both blank for a "
                    f"pass you hand over at the door, or add an email to send them a ticket"
                )
            resolved.append(
                ResolvedHolder(
                    kind=HolderKind.BEARER,
                    spec=HolderSpec.bearer(),
                    label=f"Guest of {buyer.name_en}",
                    earns_points=False,
                )
            )
            continue

        if not name:
            # F-GST-01: the door scanner has nothing else to show for an unlinked guest.
            raise OrderError(
                f"guest {index} needs a name as well as an email — "
                f"it is what the door sees when they arrive"
            )

        lowered = email.lower()
        if lowered in seen:
            raise OrderError(
                f"{email} appears twice on this order. One ticket per person per event"
            )
        seen.add(lowered)

        member = (
            await session.execute(
                text(
                    "SELECT u.id FROM users u JOIN member m ON m.user_id = u.id"
                    " WHERE lower(u.email) = :email AND m.status = 'active'"
                ),
                {"email": lowered},
            )
        ).one_or_none()

        if member is not None:
            resolved.append(
                ResolvedHolder(
                    kind=HolderKind.LINKED,
                    spec=HolderSpec.linked(member.id, email, name),
                    label=name,
                    earns_points=True,
                )
            )
            continue

        if not event.allow_unlinked_guests:
            # F-GST-12: without this the event's members-only claim is decoration.
            raise OrderError(
                f"{email} is not an active member, and this event is open to members only. "
                f"Leave the guest blank for a pass you hand over at the door instead"
            )

        resolved.append(
            ResolvedHolder(
                kind=HolderKind.UNLINKED,
                spec=HolderSpec.unlinked(email, name),
                label=name,
                earns_points=False,
            )
        )

    return resolved


# --------------------------------------------------------------------------------------
# Pricing inputs (F-PAY-01)
# --------------------------------------------------------------------------------------


async def load_code_spec(
    session: AsyncSession,
    *,
    code: str,
    member_id: uuid.UUID,
) -> tuple[uuid.UUID, CodeSpec, int]:
    """Build a `CodeSpec` from the two code tables. Returns (code_id, spec, member_uses).

    Shared with `routes/discounts.py::preview_code` so the preview and the order cannot
    disagree about what a code is.
    """
    normalized = normalize(code)
    row = (
        await session.execute(
            text(
                "SELECT code_id, code, type::text AS type, active, percent_value,"
                "       usage_limit, per_member_limit, used_count, valid_from, valid_to,"
                "       applicable_event_ids"
                "  FROM discount_code WHERE code = :code"
            ),
            {"code": normalized},
        )
    ).one_or_none()
    if row is None:
        raise OrderError(f"no discount code {normalized}")

    amounts = {
        Currency(c): Money(m, Currency(c))
        for c, m in (
            await session.execute(
                text(
                    "SELECT currency::text, amount_minor FROM discount_code_amount"
                    " WHERE code_id = :id"
                ),
                {"id": row.code_id},
            )
        ).all()
    }

    member_uses = (
        await session.execute(
            text(
                "SELECT count(*) FROM discount_code_redemption"
                " WHERE code_id = :id AND member_id = :member"
            ),
            {"id": row.code_id, "member": member_id},
        )
    ).scalar_one()

    spec = CodeSpec(
        code=row.code,
        type=DiscountType(row.type),
        active=row.active,
        usage_limit=row.usage_limit,
        used_count=row.used_count,
        per_member_limit=row.per_member_limit,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        applicable_event_ids=frozenset(row.applicable_event_ids),
        percent_value=row.percent_value,
        amounts=amounts,
    )
    return row.code_id, spec, int(member_uses)


async def unit_price(
    session: AsyncSession, *, tier_id: uuid.UUID, event_id: uuid.UUID, currency: Currency
) -> Money:
    """The price of one ticket in this tier and currency (`F-EVT-03`).

    A missing cell raises **here**, at step 3, rather than at step 7 — which is the whole
    reason `tier_price` is a matrix with no default and no derivation.
    """
    row = (
        await session.execute(
            text(
                "SELECT t.name, p.amount_minor FROM ticket_tier t"
                "  LEFT JOIN tier_price p"
                "    ON p.tier_id = t.id AND p.currency = cast(:currency AS currency)"
                " WHERE t.id = :tier_id AND t.event_id = :event_id"
            ),
            {"tier_id": tier_id, "event_id": event_id, "currency": currency.value},
        )
    ).one_or_none()
    if row is None:
        raise OrderError("no such ticket tier for this event")
    if row.amount_minor is None:
        raise CurrencyUnavailable(
            f"tier {row.name!r} has no {currency.value} price, so it cannot be bought in "
            f"{currency.value}"
        )
    return Money(row.amount_minor, currency)


async def points_rate(session: AsyncSession, currency: Currency) -> int | None:
    """`point_value[currency].minor_per_point`, or None when unconfigured (`F-EVT-11`).

    One row, the one matching this order. A function handed both rows is a function that
    can pick, and picking is the failure this schema exists to prevent.
    """
    value = (
        await session.execute(
            text(
                "SELECT minor_per_point FROM point_value"
                " WHERE currency = cast(:currency AS currency)"
            ),
            {"currency": currency.value},
        )
    ).scalar_one_or_none()
    return None if value is None else int(value)


async def payment_instructions(session: AsyncSession, currency: Currency) -> str | None:
    """How to pay in this currency (`F-PAY-04`). One row, never the other."""
    body = (
        await session.execute(
            text(
                "SELECT body FROM payment_instruction WHERE currency = cast(:currency AS currency)"
            ),
            {"currency": currency.value},
        )
    ).scalar_one_or_none()
    return None if body is None else str(body)


@dataclass(frozen=True)
class PricedOrder:
    """Everything a quote knows: the money, the holders, and the warnings."""

    quote: pricing.Quote
    holders: list[ResolvedHolder]
    code_id: uuid.UUID | None
    urgent: bool
    # F-PAY-09: within 12h the member is told the ticket may not arrive before doors.
    warnings: list[str]


async def price_order(
    session: AsyncSession,
    *,
    buyer: User,
    event: EventRow,
    tier_id: uuid.UUID,
    currency: Currency,
    guests: list[HolderInput],
    code: str | None = None,
    points_requested: int = 0,
    now: datetime.datetime | None = None,
) -> PricedOrder:
    """Price an order without creating one. The read-only half of checkout (`F-PAY-02/03`).

    Every refusal a member can hit at step 5 is raised here at step 3, which is the point:
    an error after the seats are held is an error that has to un-hold them.
    """
    now = now or datetime.datetime.now(datetime.UTC)

    # First, before the code is even looked up. `pricing.quote` checks this too, but by
    # then an unknown code has already raised "no discount code SPRING25" — which is true
    # and useless, because the member's actual mistake was applying a code *and* points.
    discounts.assert_single_discount(code, points_requested)

    if currency not in event.accepted_currencies:
        accepted = ", ".join(c.value for c in event.accepted_currencies)
        raise OrderError(f"this event does not accept {currency.value} (it accepts {accepted})")
    if event.status is not EventStatus.PUBLISHED:
        raise OrderError(f"this event is {event.status.value} and is not open for registration")

    holders = await resolve_holders(session, buyer=buyer, event=event, guests=guests)
    price = await unit_price(session, tier_id=tier_id, event_id=event.id, currency=currency)

    code_id: uuid.UUID | None = None
    spec: CodeSpec | None = None
    if code:
        code_id, spec, member_uses = await load_code_spec(session, code=code, member_id=buyer.id)
        reasons = discounts.validation_errors(
            spec, now=now, event_id=event.id, member_uses=member_uses
        )
        if reasons:
            raise OrderError("; ".join(reasons))

    balance = (
        await session.execute(
            text("SELECT points_balance FROM member WHERE user_id = :id"),
            {"id": buyer.id},
        )
    ).scalar_one_or_none()

    quote = pricing.quote(
        unit_price=price,
        ticket_count=len(holders),
        code=spec,
        points_requested=points_requested,
        points_balance=int(balance or 0),
        minor_per_point=await points_rate(session, currency),
        max_points_redeem_pct=event.max_points_redeem_pct,
    )

    until_start = event.starts_at - now
    warnings: list[str] = []
    if until_start <= datetime.timedelta(hours=HOLD_WARNING_HOURS):
        warnings.append(
            "This event starts within 12 hours. Your ticket may not arrive before doors — "
            "bring ID and we will find you by name at the door."
        )

    return PricedOrder(
        quote=quote,
        holders=holders,
        code_id=code_id if spec is not None else None,
        urgent=until_start <= datetime.timedelta(hours=URGENT_HOURS),
        warnings=warnings,
    )


# --------------------------------------------------------------------------------------
# Order creation (F-PAY-01..03, F-GST-10)
# --------------------------------------------------------------------------------------


def reference_code() -> str:
    """A short, unambiguous code the member pastes into a bank memo (`F-PAY-05`)."""
    body = "".join(secrets.choice(_REFERENCE_ALPHABET) for _ in range(_REFERENCE_LENGTH))
    return f"UT-{body}"


@dataclass(frozen=True)
class CreatedOrder:
    order_id: uuid.UUID
    reference_code: str
    priced: PricedOrder
    ticket_ids: list[uuid.UUID]
    status: OrderStatus
    hold_expires_at: datetime.datetime | None


async def create_order(
    session: AsyncSession,
    *,
    buyer: User,
    event: EventRow,
    tier_id: uuid.UUID,
    currency: Currency,
    guests: list[HolderInput],
    code: str | None = None,
    points_requested: int = 0,
    permission_affirmed: bool = False,
    waitlist_entry_id: uuid.UUID | None = None,
    # Only reached on the zero-due path, which confirms inline. Required rather than
    # defaulted: a free order whose tickets carry no QR is a member turned away at the door.
    ticket_token_secret: str,
    now: datetime.datetime | None = None,
) -> CreatedOrder:
    """Price, hold the seats, and record the order. One transaction, caller-committed.

    Order of operations is load-bearing. Pricing runs before the seats are held so a
    refusal costs nothing; the seats are held before the code is redeemed so an oversold
    event does not burn a use of the code.
    """
    now = now or datetime.datetime.now(datetime.UTC)
    priced = await price_order(
        session,
        buyer=buyer,
        event=event,
        tier_id=tier_id,
        currency=currency,
        guests=guests,
        code=code,
        points_requested=points_requested,
        now=now,
    )

    # F-PRV-05 / F-GST-11: an unlinked guest never consented to anything, so the buyer
    # affirms they have permission. Bearer tickets collect nothing and need no affirmation,
    # which is exactly why they are the surfaced default.
    if any(h.kind is HolderKind.UNLINKED for h in priced.holders) and not permission_affirmed:
        raise OrderError(
            "confirm you have each named guest's permission to share their name and email "
            "with us before registering them"
        )

    if waitlist_entry_id is not None:
        await _consume_waitlist_claim(
            session, entry_id=waitlist_entry_id, member_id=buyer.id, event_id=event.id, now=now
        )

    quote = priced.quote
    zero_due = quote.amount_due.minor == 0
    hold_expires_at = None if zero_due else now + datetime.timedelta(hours=HOLD_HOURS)

    order_id = await _insert_order(
        session,
        buyer=buyer,
        currency=currency,
        priced=priced,
        hold_expires_at=hold_expires_at,
    )

    ticket_ids = await holds.reserve_seats(
        session,
        event_id=event.id,
        tier_id=tier_id,
        order_id=order_id,
        currency=currency,
        holders=[h.spec for h in priced.holders],
    )

    if priced.code_id is not None:
        await _redeem_code(session, code_id=priced.code_id, order_id=order_id, member_id=buyer.id)

    if waitlist_entry_id is not None:
        await session.execute(
            text(
                "UPDATE waitlist_entry SET status = 'converted', order_id = :order_id"
                " WHERE id = :id"
            ),
            {"order_id": order_id, "id": waitlist_entry_id},
        )

    await write_audit(
        session,
        buyer,
        action="order.created",
        entity_type="order",
        entity_id=order_id,
        after={
            "event_id": str(event.id),
            "currency": currency.value,
            "ticket_count": len(priced.holders),
            "gross_minor": quote.gross.minor,
            "discount_minor": quote.discount.minor,
            "amount_due_minor": quote.amount_due.minor,
            "points_applied": quote.points_applied,
            "code": quote.code,
        },
    )

    status = OrderStatus.AWAITING_PAYMENT
    if zero_due:
        # F-PAY-01: "amount_due == 0 — skip payment and verification entirely." Confirm
        # immediately rather than parking a free order in a queue nobody needs to look at.
        # No officer: nobody decided, because there was nothing to pay.
        await confirm_order(
            session,
            order_id=order_id,
            actor=Actor.from_user(buyer),
            ticket_token_secret=ticket_token_secret,
        )
        status = OrderStatus.PAYMENT_CONFIRMED

    return CreatedOrder(
        order_id=order_id,
        reference_code=await _reference_of(session, order_id),
        priced=priced,
        ticket_ids=ticket_ids,
        status=status,
        hold_expires_at=hold_expires_at,
    )


async def _insert_order(
    session: AsyncSession,
    *,
    buyer: User,
    currency: Currency,
    priced: PricedOrder,
    hold_expires_at: datetime.datetime | None,
) -> uuid.UUID:
    """Insert the order, retrying only on a reference-code collision."""
    quote = priced.quote
    # Belt to the braces: the DB CHECK says never, and this says why (constraint 7).
    discounts.assert_single_discount(priced.code_id, quote.points_applied)

    for _ in range(_REFERENCE_ATTEMPTS):
        savepoint = await session.begin_nested()
        try:
            order_id = (
                await session.execute(
                    text(
                        'INSERT INTO "order"'
                        "  (member_id, kind, currency, ticket_count, gross_minor,"
                        "   discount_code_id, points_applied, discount_minor, amount_due_minor,"
                        "   status, reference_code, hold_expires_at, urgent)"
                        " VALUES (:member_id, cast(:kind AS order_kind),"
                        "         cast(:currency AS currency), :ticket_count, :gross,"
                        "         :code_id, :points, :discount, :amount_due,"
                        "         cast(:status AS order_status), :reference, :hold_expires_at,"
                        "         :urgent)"
                        " RETURNING id"
                    ),
                    {
                        "member_id": buyer.id,
                        "kind": OrderKind.EVENT.value,
                        "currency": currency.value,
                        "ticket_count": len(priced.holders),
                        "gross": quote.gross.minor,
                        "code_id": priced.code_id,
                        "points": quote.points_applied,
                        "discount": quote.discount.minor,
                        "amount_due": quote.amount_due.minor,
                        "status": OrderStatus.AWAITING_PAYMENT.value,
                        "reference": reference_code(),
                        "hold_expires_at": hold_expires_at,
                        "urgent": priced.urgent,
                    },
                )
            ).scalar_one()
        except IntegrityError as exc:
            await savepoint.rollback()
            if "reference_code" not in str(exc.orig):
                raise
            continue  # 30^8 makes this vanishingly rare; retrying is cheaper than caring
        await savepoint.commit()
        return uuid.UUID(str(order_id))

    raise OrderError("could not allocate a reference code — try again")


async def _redeem_code(
    session: AsyncSession, *, code_id: uuid.UUID, order_id: uuid.UUID, member_id: uuid.UUID
) -> None:
    """Record the redemption and increment the counter, atomically (`F-DSC-02`).

    The increment is a single statement, not a read-then-write, so two buyers racing the
    last use of a code serialize on the row and the `used_count <= usage_limit` CHECK
    refuses the loser. That refusal is the enforcement — there is no advisory lock here.
    """
    await session.execute(
        text(
            "INSERT INTO discount_code_redemption (code_id, order_id, member_id)"
            " VALUES (:code_id, :order_id, :member_id)"
        ),
        {"code_id": code_id, "order_id": order_id, "member_id": member_id},
    )
    try:
        await session.execute(
            text("UPDATE discount_code SET used_count = used_count + 1 WHERE code_id = :id"),
            {"id": code_id},
        )
    except IntegrityError as exc:
        if "discount_code_usage_within_limit" in str(exc.orig):
            raise OrderError("that code has just reached its usage limit") from exc
        raise


async def _consume_waitlist_claim(
    session: AsyncSession,
    *,
    entry_id: uuid.UUID,
    member_id: uuid.UUID,
    event_id: uuid.UUID,
    now: datetime.datetime,
) -> None:
    """Check a claimed waitlist entry is this member's, for this event, and still live."""
    entry = (
        await session.execute(
            text(
                "SELECT status::text AS status, claim_expires_at FROM waitlist_entry"
                " WHERE id = :id AND member_id = :member_id AND event_id = :event_id"
                " FOR UPDATE"
            ),
            {"id": entry_id, "member_id": member_id, "event_id": event_id},
        )
    ).one_or_none()
    if entry is None:
        raise OrderError("that waitlist claim is not yours")
    if WaitlistStatus(entry.status) is not WaitlistStatus.CLAIMED:
        raise OrderError(f"that waitlist entry is {entry.status}, not a live claim")
    if entry.claim_expires_at is not None and entry.claim_expires_at < now:
        raise OrderError("that claim has expired and the seat has gone back to the queue")


async def _reference_of(session: AsyncSession, order_id: uuid.UUID) -> str:
    reference = (
        await session.execute(
            text('SELECT reference_code FROM "order" WHERE id = :id'), {"id": order_id}
        )
    ).scalar_one()
    return str(reference)


# --------------------------------------------------------------------------------------
# Transitions
#
# The three finance writers return what happened rather than acting on it. Every one of
# them ends in an email, and an email cannot be rolled back: if the send lived inside the
# transaction, a later failure would leave a holder holding a message about a ticket that
# does not exist. So the caller commits, then sends.
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Party:
    """Somebody to write to. `user_id` is null for a holder who is not a member."""

    user_id: uuid.UUID | None
    email: str
    name: str


@dataclass(frozen=True)
class IssuedTicket:
    """One issued ticket and its QR, as the confirmation emails need it (`F-TKT-01`)."""

    ticket_id: uuid.UUID
    event_id: uuid.UUID
    event_title: str
    starts_at: datetime.datetime
    holder_user_id: uuid.UUID | None
    holder_email: str | None
    holder_name: str | None
    qr_token: str

    @property
    def is_bearer(self) -> bool:
        """No holder at all — the pass goes to the buyer, and nobody is emailed directly.

        `F-GST-14`: the buyer's portal shows their own ticket plus every bearer on their
        orders. A bearer has no address to write to, and inventing one from the buyer's
        would violate index 9b.
        """
        return self.holder_email is None


@dataclass(frozen=True)
class ConfirmedOrder:
    order_id: uuid.UUID
    reference_code: str
    amount_due: Money
    points_deducted: int
    buyer: Party
    tickets: list[IssuedTicket]


@dataclass(frozen=True)
class RejectedOrder:
    order_id: uuid.UUID
    reference_code: str
    amount_due: Money
    reason: str
    seats_released: int
    # Null only if the order somehow carries no ticket rows, which `F-GST-10` says cannot
    # happen — a ticket exists from hold time. The caller skips promotion rather than
    # crashing on the impossible case.
    event_id: uuid.UUID | None
    buyer: Party


@dataclass(frozen=True)
class RequestedProof:
    order_id: uuid.UUID
    reference_code: str
    reason: str
    buyer: Party


async def _locked_status(
    session: AsyncSession, order_id: uuid.UUID
) -> tuple[OrderStatus, uuid.UUID]:
    row = (
        await session.execute(
            text('SELECT status::text AS status, member_id FROM "order" WHERE id = :id FOR UPDATE'),
            {"id": order_id},
        )
    ).one_or_none()
    if row is None:
        raise OrderNotFound("no such order")
    return OrderStatus(row.status), row.member_id


async def _release_code_use(session: AsyncSession, order_id: uuid.UUID) -> None:
    """Give a discount code's use back to an order that will never happen.

    Shared by `cancel_order` and `reject_order` rather than copied into both: the
    redemption row is what the per-member limit counts, so leaving it charges the member a
    use for an order nobody honoured. Two copies of that rule is one copy that gets fixed.
    """
    code_id = (
        await session.execute(
            text(
                "DELETE FROM discount_code_redemption WHERE order_id = :order_id RETURNING code_id"
            ),
            {"order_id": order_id},
        )
    ).scalar_one_or_none()
    if code_id is not None:
        await session.execute(
            text("UPDATE discount_code SET used_count = used_count - 1 WHERE code_id = :id"),
            {"id": code_id},
        )


async def submit_proof(
    session: AsyncSession, *, order_id: uuid.UUID, image_ref: str, actor: User
) -> None:
    """`F-PAY-04`: the member has paid off-platform and uploaded a screenshot.

    The hold becomes indefinite by going null: `jobs._expire_stale_holds` filters on
    `hold_expires_at IS NOT NULL`, so nulling it here is the whole mechanism — there is no
    second flag saying "do not expire this one".

    **Re-submission is permitted while already `pending_verification`** (`F-PAY-06`'s
    request-new-proof). It appends a second `payment_proof` row and attempts no transition,
    which is why the state machine needs no self-edge. The alternative — sending the order
    back to `awaiting_payment` — would re-arm `hold_expires_at` and expire the seats of
    somebody who has already paid.

    `image_ref` is an opaque object key. **Nothing here interprets it**: the caller has
    already checked with `api/storage.py` that the object exists, belongs to this order,
    and is an image. That check is a route's job because it is I/O against another service.
    """
    current, _ = await _locked_status(session, order_id)
    resubmission = current is OrderStatus.PENDING_VERIFICATION
    if not resubmission:
        assert_transition(current, OrderStatus.PENDING_VERIFICATION)

    await session.execute(
        text("INSERT INTO payment_proof (order_id, image_ref) VALUES (:order_id, :image_ref)"),
        {"order_id": order_id, "image_ref": image_ref},
    )
    await session.execute(
        text(
            'UPDATE "order" SET status = cast(:status AS order_status),'
            "       hold_expires_at = NULL"
            " WHERE id = :id"
        ),
        {"status": OrderStatus.PENDING_VERIFICATION.value, "id": order_id},
    )
    await write_audit(
        session,
        actor,
        action="order.proof_submitted",
        entity_type="order",
        entity_id=order_id,
        before={"status": current.value},
        after={
            "status": OrderStatus.PENDING_VERIFICATION.value,
            # An officer reading the trail needs to tell "they paid" from "they answered a
            # request for a better screenshot" — same action, different conversation.
            "resubmission": resubmission,
        },
    )


async def confirm_order(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    actor: Actor,
    ticket_token_secret: str,
    officer_id: uuid.UUID | None = None,
    bank_reference: str | None = None,
) -> ConfirmedOrder:
    """Confirm payment: deduct points, confirm the order, issue every ticket.

    **The single writer for confirmation.** Called by the zero-due path in `create_order`
    and by the finance queue in `api/routes/finance.py` — extend this function rather than
    writing a second one, because "points are deducted exactly once, inside the
    confirmation transaction" is only checkable while there is one place to check.

    Issuance is finished here: each ticket gets a signed, event-scoped `qr_token`
    (`F-TKT-01`). What is *not* here is the sending. This function returns everything the
    caller needs to write the emails, because a domain function that sends mail cannot be
    rolled back — the transaction would abort and the holder would already hold a message
    about a ticket that does not exist. Routes and jobs send; this commits.

    `officer_id` is null on the zero-due path, which has no officer. That is not a gap in
    the record: `payment_verification` says who decided, and "nobody decided, there was
    nothing to pay" is the honest answer.
    """
    row = (
        await session.execute(
            text(
                "SELECT status::text AS status, member_id, points_applied, reference_code,"
                "       currency::text AS currency, amount_due_minor"
                ' FROM "order" WHERE id = :id FOR UPDATE'
            ),
            {"id": order_id},
        )
    ).one_or_none()
    if row is None:
        raise OrderNotFound("no such order")

    current = OrderStatus(row.status)
    assert_transition(current, OrderStatus.PAYMENT_CONFIRMED)

    # Deducted here and nowhere else. A member who abandons at the payment step never
    # reaches this line, which is what keeps their balance intact.
    if row.points_applied:
        await points.redeem(
            session,
            member_id=row.member_id,
            points=row.points_applied,
            order_id=order_id,
            actor_id=actor.actor_id,
        )

    await session.execute(
        text('UPDATE "order" SET status = cast(:status AS order_status) WHERE id = :id'),
        {"status": OrderStatus.PAYMENT_CONFIRMED.value, "id": order_id},
    )

    issued = await _issue_tickets(session, order_id, ticket_token_secret)

    # The decision record. `payment_verification` has existed since chunk 0 and this is the
    # first thing to write to it — the officer, the decision, and the bank reference they
    # matched it against, which is what makes a confirmation auditable against the bank
    # rather than only against our own state machine.
    await session.execute(
        text(
            "INSERT INTO payment_verification (order_id, officer_id, decision, bank_reference)"
            " VALUES (:order_id, :officer_id, cast(:decision AS payment_decision), :reference)"
        ),
        {
            "order_id": order_id,
            "officer_id": officer_id,
            "decision": PaymentDecision.CONFIRMED.value,
            "reference": bank_reference,
        },
    )

    await write_audit(
        session,
        actor,
        action="order.payment_confirmed",
        entity_type="order",
        entity_id=order_id,
        before={"status": current.value},
        after={
            "status": OrderStatus.PAYMENT_CONFIRMED.value,
            "points_deducted": row.points_applied,
            "tickets_issued": len(issued),
            "bank_reference": bank_reference,
        },
    )

    buyer = await _buyer_of(session, row.member_id)
    return ConfirmedOrder(
        order_id=order_id,
        reference_code=row.reference_code,
        amount_due=Money(row.amount_due_minor, Currency(row.currency)),
        points_deducted=row.points_applied,
        buyer=buyer,
        tickets=issued,
    )


async def _issue_tickets(
    session: AsyncSession, order_id: uuid.UUID, ticket_token_secret: str
) -> list[IssuedTicket]:
    """Move this order's pending tickets to `issued` and mint each one a QR (`F-TKT-01`).

    One token per ticket, each carrying its own `evt`, so a ticket cannot be walked across
    the hall to a different door. Minted inside the confirmation transaction: a token that
    exists without an `issued` row, or the reverse, is a door that disagrees with the books.
    """
    rows = (
        await session.execute(
            text(
                "SELECT t.id, t.event_id, t.holder_user_id, t.holder_email, t.holder_name,"
                "       e.title_en, e.starts_at, e.ends_at"
                "  FROM ticket t JOIN event e ON e.id = t.event_id"
                " WHERE t.order_id = :order_id AND t.status = cast(:pending AS ticket_status)"
                " ORDER BY t.id"
                "   FOR UPDATE OF t"
            ),
            {"order_id": order_id, "pending": TicketStatus.PENDING.value},
        )
    ).all()

    issued: list[IssuedTicket] = []
    for row in rows:
        token, _ = ticket_token.mint(row.id, row.event_id, row.ends_at, ticket_token_secret)
        await session.execute(
            text(
                "UPDATE ticket SET status = cast(:issued AS ticket_status),"
                "       issued_at = now(), qr_token = :token"
                " WHERE id = :id"
            ),
            {"issued": TicketStatus.ISSUED.value, "token": token, "id": row.id},
        )
        issued.append(
            IssuedTicket(
                ticket_id=row.id,
                event_id=row.event_id,
                event_title=row.title_en,
                starts_at=row.starts_at,
                holder_user_id=row.holder_user_id,
                holder_email=row.holder_email,
                holder_name=row.holder_name,
                qr_token=token,
            )
        )
    return issued


async def _buyer_of(session: AsyncSession, member_id: uuid.UUID) -> Party:
    row = (
        await session.execute(
            text("SELECT email, name_en FROM users WHERE id = :id"), {"id": member_id}
        )
    ).one()
    return Party(user_id=member_id, email=row.email, name=row.name_en)


async def reject_order(
    session: AsyncSession, *, order_id: uuid.UUID, actor: Actor, reason: str
) -> RejectedOrder:
    """`F-PAY-05`: the officer could not find the payment. Release the seats, say why.

    **No points are reversed and none should be**, however much the symmetry with
    `confirm_order` suggests otherwise. Points are deducted at confirmation, so an order
    sitting in `pending_verification` has spent nothing — writing a reversal here would
    credit a member for points they still hold. `PointsTxnType.REVERSAL` stays unwritten
    until there is a confirmed order to unwind (chunk 5b / F-PAY-10).

    Returns the event id so the caller can promote the waitlist. That promotion is *not*
    done here: it sends email, and the same reasoning that keeps mail out of
    `confirm_order` keeps it out of this one.
    """
    if not reason.strip():
        # F-PAY-05 says reject-*with-reason*. A blank one leaves a member holding no seats
        # and no explanation, and the officer with nothing to point at later.
        raise OrderError("a rejection must carry a reason the member can act on")

    current, member_id = await _locked_status(session, order_id)
    assert_transition(current, OrderStatus.REJECTED)

    released = await holds.release_seats(session, order_id)
    await _release_code_use(session, order_id)

    row = (
        await session.execute(
            text(
                "SELECT o.reference_code, o.currency::text AS currency, o.amount_due_minor,"
                "       (SELECT event_id FROM ticket WHERE order_id = o.id LIMIT 1) AS event_id"
                ' FROM "order" o WHERE o.id = :id'
            ),
            {"id": order_id},
        )
    ).one()

    await session.execute(
        text(
            'UPDATE "order" SET status = cast(:status AS order_status), hold_expires_at = NULL'
            " WHERE id = :id"
        ),
        {"status": OrderStatus.REJECTED.value, "id": order_id},
    )
    await session.execute(
        text(
            "INSERT INTO payment_verification (order_id, officer_id, decision, reason)"
            " VALUES (:order_id, :officer_id, cast(:decision AS payment_decision), :reason)"
        ),
        {
            "order_id": order_id,
            "officer_id": actor.actor_id,
            "decision": PaymentDecision.REJECTED.value,
            "reason": reason,
        },
    )
    await write_audit(
        session,
        actor,
        action="order.payment_rejected",
        entity_type="order",
        entity_id=order_id,
        before={"status": current.value},
        after={
            "status": OrderStatus.REJECTED.value,
            "reason": reason,
            "seats_released": released,
        },
    )

    return RejectedOrder(
        order_id=order_id,
        reference_code=row.reference_code,
        amount_due=Money(row.amount_due_minor, Currency(row.currency)),
        reason=reason,
        seats_released=released,
        event_id=row.event_id,
        buyer=await _buyer_of(session, member_id),
    )


async def request_new_proof(
    session: AsyncSession, *, order_id: uuid.UUID, actor: Actor, reason: str
) -> RequestedProof:
    """`F-PAY-06`: the screenshot is unreadable, or it is not the right transfer.

    **Deliberately not a state transition.** The order stays in `pending_verification`,
    which means its seats stay held indefinitely — the member has paid, or believes they
    have, and taking their seats away while asking them a question is the wrong answer.
    `payment_decision` already carried `proof_requested`; what was missing was never an
    order status, it was a decision record.
    """
    if not reason.strip():
        raise OrderError("say what is wrong with the proof, or the member cannot fix it")

    current, member_id = await _locked_status(session, order_id)
    if current is not OrderStatus.PENDING_VERIFICATION:
        raise IllegalTransition(current, OrderStatus.PENDING_VERIFICATION)

    row = (
        await session.execute(
            text('SELECT reference_code FROM "order" WHERE id = :id'), {"id": order_id}
        )
    ).one()

    await session.execute(
        text(
            "INSERT INTO payment_verification (order_id, officer_id, decision, reason)"
            " VALUES (:order_id, :officer_id, cast(:decision AS payment_decision), :reason)"
        ),
        {
            "order_id": order_id,
            "officer_id": actor.actor_id,
            "decision": PaymentDecision.PROOF_REQUESTED.value,
            "reason": reason,
        },
    )
    await write_audit(
        session,
        actor,
        action="order.proof_requested",
        entity_type="order",
        entity_id=order_id,
        before={"status": current.value},
        # The status is unchanged on purpose, and saying so explicitly stops a later reader
        # concluding the audit trail lost a transition.
        after={"status": current.value, "reason": reason},
    )

    return RequestedProof(
        order_id=order_id,
        reference_code=row.reference_code,
        reason=reason,
        buyer=await _buyer_of(session, member_id),
    )


async def cancel_order(
    session: AsyncSession, *, order_id: uuid.UUID, actor: User, reason: str | None = None
) -> int:
    """Buyer self-cancel before confirmation. Releases the seats. Returns seats released.

    Deliberately narrow. `F-PAY-10`'s refund machinery — the cutoff, the `refund_pending`
    record, reversing points — is chunk 5, and none of it is needed here: an order that has
    not been confirmed has taken no money and spent no points.
    """
    current, member_id = await _locked_status(session, order_id)
    assert_transition(current, OrderStatus.CANCELLED)

    released = await holds.release_seats(session, order_id)
    await _release_code_use(session, order_id)

    await session.execute(
        text(
            'UPDATE "order" SET status = cast(:status AS order_status), hold_expires_at = NULL'
            " WHERE id = :id"
        ),
        {"status": OrderStatus.CANCELLED.value, "id": order_id},
    )
    await write_audit(
        session,
        actor,
        action="order.cancelled",
        entity_type="order",
        entity_id=order_id,
        before={"status": current.value},
        after={"status": OrderStatus.CANCELLED.value, "reason": reason, "seats_released": released},
    )
    return released
