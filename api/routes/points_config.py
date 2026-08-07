"""What a point is worth, per currency (F-EVT-11, F-PTS-08).

§10 gives "configure points economy" to **Admin alone** — not Exec. An exec who could
re-tune the redemption value could discount an event without touching its price.

**This is a policy table, not a rate table** (PRD §6.2). `point_value[CAD]` and
`point_value[THB]` are set independently and nothing here reads both: a redemption reads
the single row matching the order's currency. There is no endpoint that returns a
relationship between the two, because there is no such relationship.

Chunk 7 extends this module with the rest of `F-PTS-08` — earn amounts, per-event
overrides, the per-transaction cap, expiry policy. What is here is what `F-EVT-11` needs.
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

router = APIRouter(tags=["points economy"])

# §10: Admin alone. Exec creates events and sets prices; the points economy is not that.
Administrator = Annotated[User, Depends(require_roles(UserRole.ADMIN))]


class PointValueView(BaseModel):
    """One currency's redemption policy. `minor_per_point` is minor units per point:
    1 for CAD means 100 pts = $1.00."""

    currency: Currency
    minor_per_point: int
    updated_at: datetime.datetime
    updated_by: uuid.UUID | None


class PointValueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The currency is in the path, one call per currency. There is deliberately no bulk
    # endpoint: a call carrying both currencies is a call that invites deriving one from
    # the other, and PRD §6.2 is explicit that Admin sets them independently.
    minor_per_point: int = Field(ge=1)


@router.get("/admin/points-config", response_model=list[PointValueView])
async def list_point_values(
    admin: Administrator,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> list[PointValueView]:
    """Every configured currency. A currency absent here cannot be enabled on an event."""
    rows = (
        await session.execute(
            text(
                "SELECT currency::text AS currency, minor_per_point, updated_at, updated_by"
                "  FROM point_value ORDER BY currency::text"
            )
        )
    ).all()
    return [
        PointValueView(
            currency=Currency(r.currency),
            minor_per_point=r.minor_per_point,
            updated_at=r.updated_at,
            updated_by=r.updated_by,
        )
        for r in rows
    ]


@router.put("/admin/points-config/{currency}", response_model=PointValueView)
async def set_point_value(
    currency: Currency,
    body: PointValueRequest,
    admin: Administrator,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> PointValueView:
    """Set one currency's point value. Audited before/after (F-PTS-08).

    Re-tuning is expected: PRD §6.2 accepts that the two currencies' values drift from real
    FX and says an Admin re-tunes `point_value[THB]` each term. That is a policy decision
    recorded in the audit log, not a calculation.
    """
    before = (
        await session.execute(
            text(
                "SELECT minor_per_point FROM point_value"
                " WHERE currency = cast(:currency AS currency)"
            ),
            {"currency": currency.value},
        )
    ).scalar_one_or_none()

    row = (
        await session.execute(
            text(
                "INSERT INTO point_value (currency, minor_per_point, updated_at, updated_by)"
                " VALUES (cast(:currency AS currency), :minor, now(), :actor)"
                " ON CONFLICT (currency) DO UPDATE"
                "   SET minor_per_point = EXCLUDED.minor_per_point,"
                "       updated_at = now(), updated_by = EXCLUDED.updated_by"
                " RETURNING currency::text AS currency, minor_per_point, updated_at, updated_by"
            ),
            {"currency": currency.value, "minor": body.minor_per_point, "actor": admin.id},
        )
    ).one()

    await write_audit(
        session,
        admin,
        action="points_config.point_value_set",
        entity_type="point_value",
        # Both sides labelled with the currency: a bare number in a trail spanning two
        # currencies records nothing (§6.2).
        before={"currency": currency.value, "minor_per_point": before} if before else None,
        after={"currency": currency.value, "minor_per_point": body.minor_per_point},
    )
    return PointValueView(
        currency=Currency(row.currency),
        minor_per_point=row.minor_per_point,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


@router.delete("/admin/points-config/{currency}", status_code=status.HTTP_204_NO_CONTENT)
async def clear_point_value(
    currency: Currency,
    admin: Administrator,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> None:
    """Unconfigure a currency. Refused while a live event accepts it.

    `F-EVT-11` blocks *publishing* a currency with no point value, but that check runs at
    publish time. Without this guard an admin could unconfigure THB afterwards and leave
    exactly the state F-EVT-11 exists to prevent: a published event whose buyers can pick
    THB, apply points, and hit a missing policy row.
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
                f"on those events before clearing point_value[{currency.value}]"
            ),
        )

    deleted = (
        await session.execute(
            text(
                "DELETE FROM point_value WHERE currency = cast(:currency AS currency)"
                " RETURNING minor_per_point"
            ),
            {"currency": currency.value},
        )
    ).scalar_one_or_none()
    if deleted is None:
        raise HTTPException(status_code=404, detail=f"point_value[{currency.value}] is not set")

    await write_audit(
        session,
        admin,
        action="points_config.point_value_cleared",
        entity_type="point_value",
        before={"currency": currency.value, "minor_per_point": deleted},
    )
