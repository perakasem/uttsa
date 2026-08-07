"""The points ledger — redemption half (`F-PTS-01..03`).

`points_transaction` is append-only in three layers (policy, revoked grant, raising
trigger), so everything here inserts and nothing updates. The one `UPDATE` is to
`member.points_balance`, which is a **cache**: the ledger is the truth, and `F-PTS-02`'s
drift check (chunk 7) reconciles the two.

This module deliberately implements only `redeem`. Earning at check-in (`F-PTS-04`),
expiry, reversal, and the drift job are chunk 7, and each needs machinery — an attendance
row, a scheduled job, a negative-balance rule — that does not exist yet. What is here is
what checkout needs and no more.

**Points are deducted on finance confirmation, never at checkout.** The only caller is
`orders.confirm_order`. A member who abandons at the payment step keeps their balance,
which is `F-PAY-01`'s acceptance criterion and a test in `tests/test_order_lifecycle.py`.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import PointsTxnType
from api.domain.errors import InsufficientPoints


async def redeem(
    session: AsyncSession,
    *,
    member_id: uuid.UUID,
    points: int,
    order_id: uuid.UUID,
    actor_id: uuid.UUID,
    reason: str = "event registration",
) -> int:
    """Spend `points` from a member's balance. Returns the new balance.

    The member row is taken `FOR UPDATE` before the balance is read, for the same reason
    the event row is in `holds.reserve_seats`: two confirmations racing on one balance is a
    read-then-write, and the symptom is a member who spent more points than they held.

    Raises `InsufficientPoints`, which leaves the caller's transaction to be rolled back.
    """
    if points < 0:
        raise ValueError(f"redeem takes a positive number of points, got {points}")
    if points == 0:
        # Not an error — most orders redeem nothing — but it must not write a ledger row.
        # A zero-amount transaction is noise in the one table that has to stay auditable.
        balance = (
            await session.execute(
                text("SELECT points_balance FROM member WHERE user_id = :id"),
                {"id": member_id},
            )
        ).scalar_one()
        return int(balance)

    # The lock, before the read. This is the entire concurrency control.
    locked = (
        await session.execute(
            text("SELECT points_balance FROM member WHERE user_id = :id FOR UPDATE"),
            {"id": member_id},
        )
    ).one_or_none()
    if locked is None:
        raise ValueError(f"no member row for {member_id}")
    balance = int(locked[0])

    if points > balance:
        raise InsufficientPoints(requested=points, balance=balance)

    new_balance = balance - points

    # Negative amount: the ledger records the movement, and a redemption moves points out.
    # Summing the column has to give the balance (F-PTS-02), so the sign is load-bearing.
    await session.execute(
        text(
            "INSERT INTO points_transaction"
            "  (member_id, type, amount, reason, order_id, actor_id, balance_after)"
            " VALUES (:member_id, cast(:type AS points_txn_type), :amount, :reason,"
            "         :order_id, :actor_id, :balance_after)"
        ),
        {
            "member_id": member_id,
            "type": PointsTxnType.REDEEM.value,
            "amount": -points,
            "reason": reason,
            "order_id": order_id,
            "actor_id": actor_id,
            "balance_after": new_balance,
        },
    )

    await session.execute(
        text("UPDATE member SET points_balance = :balance WHERE user_id = :id"),
        {"balance": new_balance, "id": member_id},
    )
    return new_balance
