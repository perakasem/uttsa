"""Discount codes (F-DSC-01..06). Pure — no session, no clock of its own.

The load-bearing rule is `F-DSC-05`: **a `percent` code is currency-agnostic; a `flat` code
carries an amount per currency.** A flat code asked for an amount in a currency it does not
define has no answer, and `CurrencyUnavailable` is that answer. There is no fallback to the
currency it does define, no "nearest" currency, and no conversion — a `flat` CAD code applied
to a THB order is rejected, never converted (PRD §6.2).

`now` is always a parameter. A validity window that reads the clock cannot be tested at the
boundary it exists to defend.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field

from api.db.models import DiscountType
from api.domain.errors import CurrencyUnavailable
from api.domain.money import Currency, Money


def normalize(code: str) -> str:
    """`F-DSC-03`: case-insensitive on input, stored normalized.

    Matches the `discount_code_normalized` CHECK exactly. If these two ever disagree the
    insert fails loudly rather than minting a second row for the same code.
    """
    return code.strip().upper()


@dataclass(frozen=True)
class CodeSpec:
    """A discount code as the domain layer sees it. Built from the two tables by the route."""

    code: str
    type: DiscountType
    active: bool
    usage_limit: int
    used_count: int
    per_member_limit: int
    valid_from: datetime.datetime
    valid_to: datetime.datetime
    # Empty means every event (F-DSC-01).
    applicable_event_ids: frozenset[uuid.UUID] = frozenset()
    # `percent` only. The DB shape CHECK keeps this null on a flat code.
    percent_value: int | None = None
    # `flat` only: one amount per currency it defines. A currency absent from this mapping
    # is a currency the code cannot be used in — that is the whole point (F-DSC-05).
    amounts: Mapping[Currency, Money] = field(default_factory=dict)

    def defines(self, currency: Currency) -> bool:
        return self.type is DiscountType.PERCENT or currency in self.amounts


def applied_to(gross: Money, code: CodeSpec) -> Money:
    """The discount this code takes off `gross`, in `gross`'s currency and no other.

    Never exceeds `gross` — a 100%-off code on a $20 order discounts $20, not more, so
    `amount_due` cannot go negative and turn into a refund nobody authorized.
    """
    if code.type is DiscountType.PERCENT:
        if code.percent_value is None:
            raise ValueError(f"percent code {code.code} carries no percent_value")
        # Floor, not round: the discount is the amount given away, and rounding a
        # fractional cent up gives away a cent nobody approved. Deterministic either way,
        # but only one of the two is defensible to a finance officer.
        discount = Money(gross.minor * code.percent_value // 100, gross.currency)
    else:
        amount = code.amounts.get(gross.currency)
        if amount is None:
            defined = ", ".join(sorted(c.value for c in code.amounts)) or "no currency"
            raise CurrencyUnavailable(
                f"code {code.code} defines no {gross.currency.value} amount "
                f"(it defines {defined}). It cannot be applied to a "
                f"{gross.currency.value} order."
            )
        # Belt to the braces: `amounts` is keyed by currency, so this can only fail if a
        # caller built the mapping wrong. Money's own comparison would raise anyway.
        discount = amount

    # Both operands are in gross's currency, so this comparison cannot raise.
    return gross if discount > gross else discount


def assert_single_discount(discount_code: object | None, points_applied: int) -> None:
    """`F-DSC-06` / decision D6: exactly one discount per order, never both.

    The 400 half of constraint 7. The DB CHECK `order_one_discount` is the other half and
    both must fire — the API says why, the constraint says never.

    The first argument is deliberately untyped beyond nullability: only its presence is in
    question, and callers hold the code at different stages — a `uuid` in a route, a
    `CodeSpec` in `pricing.quote`. Narrowing it to `uuid.UUID` would push one of them into
    keeping a second copy of this rule, and a rule with two copies is a rule with two
    behaviours.
    """
    if discount_code is not None and points_applied > 0:
        raise ValueError(
            "points and discount codes do not stack — apply one or the other, not both"
        )


def validation_errors(
    code: CodeSpec,
    *,
    now: datetime.datetime,
    event_id: uuid.UUID,
    member_uses: int,
) -> list[str]:
    """Everything wrong with using this code on this event, right now (`F-DSC-01`, `F-DSC-02`).

    Returns reasons rather than a bool: "that code is not valid" sends a member to email an
    exec, and the exec then has to work out which of six rules was the one that bit.

    Deliberately does **not** check currency — that is `applied_to`'s job, because the
    answer depends on the order's currency and not on the code alone.
    """
    reasons: list[str] = []
    if not code.active:
        reasons.append(f"code {code.code} is no longer active")
    if now < code.valid_from:
        reasons.append(f"code {code.code} is not valid until {code.valid_from.date()}")
    if now > code.valid_to:
        reasons.append(f"code {code.code} expired on {code.valid_to.date()}")
    if code.used_count >= code.usage_limit:
        reasons.append(f"code {code.code} has reached its usage limit")
    if member_uses >= code.per_member_limit:
        reasons.append(
            f"you have already used code {code.code} "
            f"{member_uses} time{'s' if member_uses != 1 else ''}"
        )
    if code.applicable_event_ids and event_id not in code.applicable_event_ids:
        reasons.append(f"code {code.code} does not apply to this event")
    return reasons
