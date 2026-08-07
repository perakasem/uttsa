"""The `F-PAY-01` pricing formula. Pure — no session, no clock, no config lookup.

```
gross      = tier.price[currency] × ticket_count
discount   = code.applied_to(gross)          # exactly one of these two, never both (D6)
           | min(points × point_value[currency], max_points_redeem_pct × gross)
amount_due = max(0, gross − discount)
```

Three properties this module exists to guarantee, all of them easy to lose:

*The currency is fixed before any arithmetic begins.* Every term is a `Money` in the order's
currency. `unit_price.currency` is the only currency named anywhere in this file, and every
other amount is built from it — so there is no expression here that could read a second one
even by mistake. `point_value` arrives already resolved to the one row matching this order
(`minor_per_point`), because a function handed both rows is a function that can pick.

*Exactly one discount.* `assert_single_discount` runs before anything is computed, so a
request carrying both a code and points is refused rather than silently resolved in favour
of whichever branch is written first.

*Points that buy nothing are not spent.* `max_points_redeem_pct` caps the discount, and a
member who offers 5000 points against a cap worth 200 is charged for 200 points, not 5000.
Read literally, `F-PAY-01`'s `min()` spends them all — that is a transcription of the
formula, not of the intent, and the difference only shows up in the ledger a month later.
`amount_due` is identical either way; `points_applied` is not, and `points_applied` is what
chunk 5 deducts.

Rounding is **floor** everywhere, matching `discounts.applied_to`: a discount is money given
away, and rounding a fractional cent up gives away a cent nobody approved.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from api.domain import discounts
from api.domain.discounts import CodeSpec
from api.domain.errors import InsufficientPoints, PointsNotConfigured
from api.domain.money import Money


@dataclass(frozen=True)
class Quote:
    """What an order will cost, and what it will cost the member in points.

    Every `Money` here is in the same currency. `points_applied` is the clamped figure —
    what the member actually spends — and is what belongs on the order row.
    """

    gross: Money
    discount: Money
    amount_due: Money
    points_applied: int
    # The ceiling points could reach on this order, or None when no points were offered.
    # Surfaced so the checkout page can say "points cover at most $X of this order"
    # rather than silently ignoring the rest of what the member typed.
    points_cap: Money | None
    code: str | None


def quote(
    *,
    unit_price: Money,
    ticket_count: int,
    code: CodeSpec | None = None,
    points_requested: int = 0,
    points_balance: int = 0,
    minor_per_point: int | None = None,
    max_points_redeem_pct: Decimal,
) -> Quote:
    """Price an order. Raises rather than guessing; every raise is a 400 at the route.

    `minor_per_point` is `point_value[currency].minor_per_point` — the single row matching
    this order's currency, resolved by the caller. `None` means no row exists, which is
    `PointsNotConfigured` and never a zero rate.
    """
    if ticket_count < 1:
        raise ValueError(f"an order carries at least one ticket, got {ticket_count}")
    if points_requested < 0:
        raise ValueError(f"points_requested cannot be negative, got {points_requested}")

    # Before any arithmetic: a request carrying both is refused, not resolved. The DB CHECK
    # `order_one_discount` is the other half of constraint 7 (F-DSC-06, decision D6).
    discounts.assert_single_discount(code, points_requested)

    gross = unit_price * ticket_count

    if code is not None:
        # applied_to already clamps to gross and already raises CurrencyUnavailable for a
        # flat code that defines no amount in this currency. Do not second-guess either.
        discount = discounts.applied_to(gross, code)
        return Quote(
            gross=gross,
            discount=discount,
            amount_due=gross - discount,
            points_applied=0,
            points_cap=None,
            code=code.code,
        )

    if points_requested == 0:
        zero = Money(0, gross.currency)
        return Quote(
            gross=gross,
            discount=zero,
            amount_due=gross,
            points_applied=0,
            points_cap=None,
            code=None,
        )

    if points_requested > points_balance:
        raise InsufficientPoints(requested=points_requested, balance=points_balance)
    if minor_per_point is None:
        raise PointsNotConfigured(
            f"no point_value is configured for {gross.currency.value}, "
            f"so points cannot be redeemed on this order"
        )

    # Decimal, not float: max_points_redeem_pct is numeric(3,2) and a binary float turns
    # 0.50 × an odd number of cents into a value that is off by one in one direction only.
    cap = Money(int(Decimal(gross.minor) * max_points_redeem_pct), gross.currency)
    offered = Money(points_requested * minor_per_point, gross.currency)
    discount = offered if offered < cap else cap

    # The clamp. Ceiling, because a partial point cannot be spent and the member must not
    # be handed a discount they did not pay for; with the cap floored above, this can only
    # round up to the number of points that exactly covers `discount`.
    points_applied = math.ceil(discount.minor / minor_per_point)

    return Quote(
        gross=gross,
        discount=discount,
        amount_due=gross - discount,
        points_applied=points_applied,
        points_cap=cap,
        code=None,
    )
