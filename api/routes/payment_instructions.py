"""How to pay, per currency (`F-PAY-04`, PRD §7.1).

Interac e-Transfer for CAD, Thai bank / PromptPay for THB. Deliberately shaped exactly like
`points_config.py`, and for the same reason: **two independent facts about two banking
systems, never one fact expressed twice.** One call per currency, no bulk endpoint. A call
carrying both currencies is a call that invites deriving one from the other, and there is
nothing to derive — a Thai bank account is not a function of a Canadian one.

§10 gives this to **Admin alone.** It is the account the money lands in; an exec who could
edit it could redirect payment for an event they created.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import write_audit
from api.auth.dependencies import require_roles
from api.db.models import User, UserRole
from api.db.session import session_dependency
from api.domain.money import Currency

router = APIRouter(tags=["payment instructions"])

Administrator = Annotated[User, Depends(require_roles(UserRole.ADMIN))]


class PaymentInstructionView(BaseModel):
    currency: Currency
    body: str
    updated_at: datetime.datetime
    updated_by: uuid.UUID | None


class PaymentInstructionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The currency is in the path. See the module docstring before adding a bulk variant.
    body: str = Field(min_length=1)


@router.get("/admin/payment-instructions", response_model=list[PaymentInstructionView])
async def list_payment_instructions(
    admin: Administrator,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> list[PaymentInstructionView]:
    """Every configured currency. A currency absent here has nowhere for a member to pay."""
    rows = (
        await session.execute(
            text(
                "SELECT currency::text AS currency, body, updated_at, updated_by"
                "  FROM payment_instruction ORDER BY currency::text"
            )
        )
    ).all()
    return [
        PaymentInstructionView(
            currency=Currency(r.currency),
            body=r.body,
            updated_at=r.updated_at,
            updated_by=r.updated_by,
        )
        for r in rows
    ]


@router.put("/admin/payment-instructions/{currency}", response_model=PaymentInstructionView)
async def set_payment_instruction(
    currency: Currency,
    body: PaymentInstructionRequest,
    admin: Administrator,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> PaymentInstructionView:
    """Set one currency's payment instructions. Audited before/after (`F-AUD-01`)."""
    if not body.body.strip():
        # The DB CHECK says the same thing; this says why. A blank instruction renders as
        # "no payment needed", which is the one reading it must never have.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="payment instructions cannot be blank",
        )

    before = (
        await session.execute(
            text(
                "SELECT body FROM payment_instruction WHERE currency = cast(:currency AS currency)"
            ),
            {"currency": currency.value},
        )
    ).scalar_one_or_none()

    row = (
        await session.execute(
            text(
                "INSERT INTO payment_instruction (currency, body, updated_at, updated_by)"
                " VALUES (cast(:currency AS currency), :body, now(), :actor)"
                " ON CONFLICT (currency) DO UPDATE"
                "   SET body = EXCLUDED.body, updated_at = now(),"
                "       updated_by = EXCLUDED.updated_by"
                " RETURNING currency::text AS currency, body, updated_at, updated_by"
            ),
            {"currency": currency.value, "body": body.body, "actor": admin.id},
        )
    ).one()

    await write_audit(
        session,
        admin,
        action="payment_instructions.set",
        entity_type="payment_instruction",
        # Both sides labelled with the currency: an unlabelled body in a trail spanning two
        # currencies records nothing (§6.2).
        before={"currency": currency.value, "body": before} if before else None,
        after={"currency": currency.value, "body": body.body},
    )
    return PaymentInstructionView(
        currency=Currency(row.currency),
        body=row.body,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


@router.delete("/admin/payment-instructions/{currency}", status_code=status.HTTP_204_NO_CONTENT)
async def clear_payment_instruction(
    currency: Currency,
    admin: Administrator,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> None:
    """Unconfigure a currency. Refused while a published event accepts it.

    The same guard `points_config` carries, for the same failure: without it an admin could
    clear the THB instructions after publish and leave a member at step 5 holding a
    reference code and no account to send it to.
    """
    blocking = (
        await session.execute(
            text(
                "SELECT count(*) FROM event"
                " WHERE status = 'published'"
                "   AND cast(:currency AS currency) = ANY(accepted_currencies)"
            ),
            {"currency": currency.value},
        )
    ).scalar_one()
    if blocking:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"{blocking} published event(s) accept {currency.value} — stop accepting it "
                f"on those events before clearing the {currency.value} payment instructions"
            ),
        )

    deleted = (
        await session.execute(
            text(
                "DELETE FROM payment_instruction WHERE currency = cast(:currency AS currency)"
                " RETURNING body"
            ),
            {"currency": currency.value},
        )
    ).scalar_one_or_none()
    if deleted is None:
        raise HTTPException(
            status_code=404, detail=f"no {currency.value} payment instructions are set"
        )

    await write_audit(
        session,
        admin,
        action="payment_instructions.cleared",
        entity_type="payment_instruction",
        before={"currency": currency.value, "body": deleted},
    )
