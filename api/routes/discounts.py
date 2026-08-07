"""Discount codes (F-DSC-01..06).

§10: Exec and Admin create and edit codes. A finance officer confirms money, not price.

The endpoint shape enforces `F-DSC-05` structurally. A `flat` code's amounts arrive as a
map keyed by currency, every entry hand-entered; there is no field that could be read as
"the amount" with the currency implied, because such a field is exactly what a later
refactor turns into a converted one. A `percent` code carries no amount at all.

**Preview deliberately quotes no total.** It answers "may I use this code, and what does it
do in THIS currency" — not "what will I pay". The `F-PAY-01` pricing formula is chunk 4's
and is server-authoritative; an endpoint here that accepted a `gross` from the client would
be accepting a client-supplied amount (NFR-SEC-03), which is the thing that must never
happen.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import write_audit
from api.auth.dependencies import CurrentUser, require_roles
from api.db.models import DiscountType, User, UserRole
from api.db.session import session_dependency
from api.domain.discounts import CodeSpec, normalize, validation_errors
from api.domain.money import Currency, MoneySchema

router = APIRouter(tags=["discount codes"])

Organizer = Annotated[User, Depends(require_roles(UserRole.EXEC, UserRole.ADMIN))]


class DiscountCodeView(BaseModel):
    code_id: uuid.UUID
    code: str
    type: DiscountType
    active: bool
    percent_value: int | None
    # One entry per currency the code defines, each with its own label. Never a bare
    # number, and never a single amount with the currency left to the reader (§6.2).
    amounts: list[MoneySchema]
    usage_limit: int
    per_member_limit: int
    used_count: int
    valid_from: datetime.datetime
    valid_to: datetime.datetime
    applicable_event_ids: list[uuid.UUID]
    created_at: datetime.datetime


class CodePreviewView(BaseModel):
    """What a code does in one currency. Carries no total — see the module docstring."""

    code: str
    type: DiscountType
    usable: bool
    reasons: list[str]
    percent_value: int | None = None
    flat_amount: MoneySchema | None = None


class DiscountCodeCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    type: DiscountType
    usage_limit: int = Field(ge=1)
    valid_from: datetime.datetime
    valid_to: datetime.datetime
    per_member_limit: int = Field(default=1, ge=1)
    # Empty means every event (F-DSC-01).
    applicable_event_ids: list[uuid.UUID] = []
    percent_value: int | None = Field(default=None, ge=1, le=100)
    # `flat` only. Keyed by currency because a flat code is currency-bound (F-DSC-05):
    # {"CAD": 500} is a code usable on CAD orders and on no others.
    amounts_minor: dict[Currency, int] = {}

    @model_validator(mode="after")
    def _shape(self) -> DiscountCodeCreateRequest:
        """Mirror the `discount_code_shape` CHECK, so the 400 explains what the DB refuses."""
        if self.type is DiscountType.PERCENT:
            if self.percent_value is None:
                raise ValueError("a percent code needs percent_value")
            if self.amounts_minor:
                raise ValueError(
                    "a percent code is currency-agnostic and carries no per-currency amounts"
                )
        else:
            if self.percent_value is not None:
                raise ValueError("a flat code carries per-currency amounts, not percent_value")
            if not self.amounts_minor:
                raise ValueError(
                    "a flat code needs an amount for at least one currency — it is usable "
                    "only in the currencies it defines, and amounts are never derived"
                )
            if any(minor < 0 for minor in self.amounts_minor.values()):
                raise ValueError("amounts_minor must not be negative")
        if self.valid_to <= self.valid_from:
            raise ValueError("valid_to must be after valid_from")
        return self


class DiscountCodeUpdateRequest(BaseModel):
    """Edit (F-DSC-04). `code` and `type` are immutable — changing either is a new code."""

    model_config = ConfigDict(extra="forbid")

    usage_limit: int | None = Field(default=None, ge=1)
    per_member_limit: int | None = Field(default=None, ge=1)
    valid_from: datetime.datetime | None = None
    valid_to: datetime.datetime | None = None
    applicable_event_ids: list[uuid.UUID] | None = None
    percent_value: int | None = Field(default=None, ge=1, le=100)
    amounts_minor: dict[Currency, int] | None = None
    active: bool | None = None


async def _view(session: AsyncSession, code_id: uuid.UUID) -> DiscountCodeView:
    row = (
        await session.execute(
            text(
                "SELECT c.code_id, c.code, c.type::text AS type, c.active, c.percent_value,"
                "       c.usage_limit, c.per_member_limit, c.used_count, c.valid_from,"
                "       c.valid_to, c.applicable_event_ids, c.created_at,"
                "       coalesce((SELECT array_agg(a.currency::text ORDER BY a.currency::text)"
                "                   FROM discount_code_amount a"
                "                  WHERE a.code_id = c.code_id), '{}') AS currencies,"
                "       coalesce((SELECT array_agg(a.amount_minor ORDER BY a.currency::text)"
                "                   FROM discount_code_amount a"
                "                  WHERE a.code_id = c.code_id), '{}') AS amounts"
                "  FROM discount_code c WHERE c.code_id = :id"
            ),
            {"id": code_id},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such discount code")
    return DiscountCodeView(
        code_id=row.code_id,
        code=row.code,
        type=DiscountType(row.type),
        active=row.active,
        percent_value=row.percent_value,
        amounts=[
            MoneySchema(minor=minor, currency=Currency(code))
            for code, minor in zip(row.currencies, row.amounts, strict=True)
        ],
        usage_limit=row.usage_limit,
        per_member_limit=row.per_member_limit,
        used_count=row.used_count,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        applicable_event_ids=list(row.applicable_event_ids),
        created_at=row.created_at,
    )


@router.post(
    "/exec/discount-codes",
    response_model=DiscountCodeView,
    status_code=status.HTTP_201_CREATED,
)
async def create_code(
    body: DiscountCodeCreateRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DiscountCodeView:
    """Create a code (F-DSC-01). Stored normalized, so `spring25` and `SPRING25` are one."""
    code = normalize(body.code)
    try:
        code_id = (
            await session.execute(
                text(
                    "INSERT INTO discount_code (code, type, percent_value, usage_limit,"
                    "  per_member_limit, valid_from, valid_to, applicable_event_ids)"
                    " VALUES (:code, cast(:type AS discount_type), :percent_value,"
                    "  :usage_limit, :per_member_limit, :valid_from, :valid_to,"
                    "  cast(:event_ids AS uuid[]))"
                    " RETURNING code_id"
                ),
                {
                    "code": code,
                    "type": body.type.value,
                    "percent_value": body.percent_value,
                    "usage_limit": body.usage_limit,
                    "per_member_limit": body.per_member_limit,
                    "valid_from": body.valid_from,
                    "valid_to": body.valid_to,
                    "event_ids": [str(e) for e in body.applicable_event_ids],
                },
            )
        ).scalar_one()
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail=f"code {code} already exists") from exc

    for currency, minor in body.amounts_minor.items():
        await session.execute(
            text(
                "INSERT INTO discount_code_amount (code_id, currency, amount_minor)"
                " VALUES (:id, cast(:currency AS currency), :minor)"
            ),
            {"id": code_id, "currency": currency.value, "minor": minor},
        )

    await write_audit(
        session,
        organizer,
        action="discount_code.created",
        entity_type="discount_code",
        entity_id=code_id,
        after={
            "code": code,
            "type": body.type.value,
            "percent_value": body.percent_value,
            # Per-currency, labelled. A combined figure would mean nothing (§6.2).
            "amounts_minor": {c.value: m for c, m in body.amounts_minor.items()},
            "usage_limit": body.usage_limit,
        },
    )
    return await _view(session, code_id)


@router.get("/exec/discount-codes", response_model=list[DiscountCodeView])
async def list_codes(
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    active: Annotated[bool | None, Query()] = None,
) -> list[DiscountCodeView]:
    ids = (
        await session.execute(
            text(
                "SELECT code_id FROM discount_code"
                # Cast both sides: a bare `:active IS NULL` gives asyncpg nothing to infer
                # the bind's type from and raises AmbiguousParameterError.
                " WHERE (cast(:active AS boolean) IS NULL"
                "        OR active = cast(:active AS boolean))"
                " ORDER BY created_at DESC"
            ),
            {"active": active},
        )
    ).scalars()
    return [await _view(session, code_id) for code_id in ids]


@router.get("/exec/discount-codes/{code_id}", response_model=DiscountCodeView)
async def get_code(
    code_id: uuid.UUID,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DiscountCodeView:
    return await _view(session, code_id)


@router.patch("/exec/discount-codes/{code_id}", response_model=DiscountCodeView)
async def update_code(
    code_id: uuid.UUID,
    body: DiscountCodeUpdateRequest,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DiscountCodeView:
    """Edit a code (F-DSC-04). Audited with before/after.

    `usage_limit` cannot be lowered below `used_count`: the DB CHECK refuses it, and
    rightly — the redemptions already happened and the code cannot un-happen them.
    """
    before = await _view(session, code_id)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return before

    scalar_changes = {k: v for k, v in changes.items() if k != "amounts_minor"}
    if scalar_changes:
        assignments = []
        params: dict[str, Any] = {"id": code_id}
        for field_name, value in scalar_changes.items():
            if field_name == "applicable_event_ids":
                assignments.append("applicable_event_ids = cast(:event_ids AS uuid[])")
                params["event_ids"] = [str(e) for e in value]
            else:
                assignments.append(f"{field_name} = :{field_name}")
                params[field_name] = value
        try:
            await session.execute(
                text(f"UPDATE discount_code SET {', '.join(assignments)} WHERE code_id = :id"),
                params,
            )
        except IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"usage_limit cannot be below used_count ({before.used_count})",
            ) from exc

    if body.amounts_minor is not None:
        if before.type is DiscountType.PERCENT:
            raise HTTPException(
                status_code=400,
                detail="a percent code is currency-agnostic and carries no amounts",
            )
        # Replace wholesale: dropping a currency is how an exec withdraws a code from it,
        # and a merge would make that impossible to express.
        await session.execute(
            text("DELETE FROM discount_code_amount WHERE code_id = :id"), {"id": code_id}
        )
        for currency, minor in body.amounts_minor.items():
            await session.execute(
                text(
                    "INSERT INTO discount_code_amount (code_id, currency, amount_minor)"
                    " VALUES (:id, cast(:currency AS currency), :minor)"
                ),
                {"id": code_id, "currency": currency.value, "minor": minor},
            )

    after = await _view(session, code_id)
    await write_audit(
        session,
        organizer,
        action="discount_code.updated",
        entity_type="discount_code",
        entity_id=code_id,
        before=before.model_dump(mode="json"),
        after=after.model_dump(mode="json"),
    )
    return after


@router.post("/exec/discount-codes/{code_id}/deactivate", response_model=DiscountCodeView)
async def deactivate_code(
    code_id: uuid.UUID,
    organizer: Organizer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DiscountCodeView:
    """Deactivate, never delete (F-DSC-04).

    A redeemed code is part of the financial record; deleting the row would cascade its
    redemptions away and leave orders referencing a discount nobody can account for.
    """
    before = await _view(session, code_id)
    await session.execute(
        text("UPDATE discount_code SET active = false WHERE code_id = :id"), {"id": code_id}
    )
    await write_audit(
        session,
        organizer,
        action="discount_code.deactivated",
        entity_type="discount_code",
        entity_id=code_id,
        before={"active": before.active},
        after={"active": False},
    )
    return await _view(session, code_id)


@router.get("/discount-codes/{code}/preview", response_model=CodePreviewView)
async def preview_code(
    code: str,
    user: CurrentUser,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    event_id: Annotated[uuid.UUID, Query()],
    currency: Annotated[Currency, Query()],
) -> CodePreviewView:
    """May this member use this code, on this event, in this currency? (F-DSC-01, F-DSC-05)

    **A `flat` code that defines no amount in `currency` is rejected here, with an error
    naming both currencies. It is never converted** — there is no rate to convert with and
    inventing one is the failure this whole schema is built to prevent.
    """
    normalized = normalize(code)
    row = (
        await session.execute(
            text(
                "SELECT c.code_id, c.code, c.type::text AS type, c.active, c.percent_value,"
                "       c.usage_limit, c.per_member_limit, c.used_count, c.valid_from,"
                "       c.valid_to, c.applicable_event_ids"
                "  FROM discount_code c WHERE c.code = :code"
            ),
            {"code": normalized},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"no code {normalized}")

    amounts = {
        Currency(c): MoneySchema(minor=m, currency=Currency(c))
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

    code_type = DiscountType(row.type)
    if code_type is DiscountType.FLAT and currency not in amounts:
        defined = ", ".join(sorted(c.value for c in amounts)) or "no currency"
        raise HTTPException(
            status_code=400,
            detail=(
                f"code {normalized} defines no {currency.value} amount (it defines "
                f"{defined}) and cannot be applied to a {currency.value} order"
            ),
        )

    member_uses = (
        await session.execute(
            text(
                "SELECT count(*) FROM discount_code_redemption"
                " WHERE code_id = :id AND member_id = :member"
            ),
            {"id": row.code_id, "member": user.id},
        )
    ).scalar_one()

    spec = CodeSpec(
        code=row.code,
        type=code_type,
        active=row.active,
        usage_limit=row.usage_limit,
        used_count=row.used_count,
        per_member_limit=row.per_member_limit,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        applicable_event_ids=frozenset(row.applicable_event_ids),
        percent_value=row.percent_value,
        amounts={c: m.to_money() for c, m in amounts.items()},
    )
    reasons = validation_errors(
        spec,
        now=datetime.datetime.now(datetime.UTC),
        event_id=event_id,
        member_uses=int(member_uses),
    )

    return CodePreviewView(
        code=row.code,
        type=code_type,
        usable=not reasons,
        reasons=reasons,
        percent_value=row.percent_value,
        flat_amount=amounts.get(currency),
    )
