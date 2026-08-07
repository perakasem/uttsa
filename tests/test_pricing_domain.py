"""The `F-PAY-01` pricing formula, pure layer.

The gate this file carries: **`amount_due` is computed here and nowhere else.** Every
route-level test asserting a tampered payload is rejected is only meaningful because the
number it compares against comes from this function.

Marked `currency` throughout. Every case fixes one currency and asserts the result stays in
it; the flat-code cases are the ones that would go silently wrong if a conversion path were
ever added.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest

from api.db.models import DiscountType
from api.domain.discounts import CodeSpec
from api.domain.errors import (
    CurrencyMismatch,
    CurrencyUnavailable,
    InsufficientPoints,
    PointsNotConfigured,
)
from api.domain.money import Currency, Money
from api.domain.pricing import quote

pytestmark = pytest.mark.currency

NOW = datetime.datetime(2026, 8, 6, 12, 0, tzinfo=datetime.UTC)
EVENT_ID = uuid.uuid4()

HALF = Decimal("0.50")

CAD = Currency.CAD
THB = Currency.THB


def percent_code(value: int = 25, **overrides: object) -> CodeSpec:
    defaults: dict[str, object] = {
        "code": "SPRING25",
        "type": DiscountType.PERCENT,
        "active": True,
        "usage_limit": 100,
        "used_count": 0,
        "per_member_limit": 1,
        "valid_from": NOW - datetime.timedelta(days=1),
        "valid_to": NOW + datetime.timedelta(days=30),
        "percent_value": value,
    }
    return CodeSpec(**(defaults | overrides))  # type: ignore[arg-type]


def flat_code(amounts: dict[Currency, Money], **overrides: object) -> CodeSpec:
    defaults: dict[str, object] = {
        "code": "FIVEOFF",
        "type": DiscountType.FLAT,
        "active": True,
        "usage_limit": 100,
        "used_count": 0,
        "per_member_limit": 1,
        "valid_from": NOW - datetime.timedelta(days=1),
        "valid_to": NOW + datetime.timedelta(days=30),
        "amounts": amounts,
    }
    return CodeSpec(**(defaults | overrides))  # type: ignore[arg-type]


class TestGross:
    def test_gross_is_unit_price_times_ticket_count(self) -> None:
        # F-GST-01/F-GST-10: an order of four is priced as four, not one.
        result = quote(unit_price=Money(2500, CAD), ticket_count=4, max_points_redeem_pct=HALF)
        assert result.gross == Money(10000, CAD)
        assert result.amount_due == Money(10000, CAD)
        assert result.discount == Money(0, CAD)

    def test_a_single_ticket_is_the_unit_price(self) -> None:
        result = quote(unit_price=Money(2500, CAD), ticket_count=1, max_points_redeem_pct=HALF)
        assert result.amount_due == Money(2500, CAD)

    def test_zero_tickets_is_not_an_order(self) -> None:
        with pytest.raises(ValueError, match="at least one ticket"):
            quote(unit_price=Money(2500, CAD), ticket_count=0, max_points_redeem_pct=HALF)

    def test_a_free_tier_costs_nothing(self) -> None:
        # The amount_due == 0 path (F-PAY-01) — it must exist, so it must be priceable.
        result = quote(unit_price=Money(0, CAD), ticket_count=3, max_points_redeem_pct=HALF)
        assert result.amount_due == Money(0, CAD)


class TestCodeDiscounts:
    def test_a_percent_code_comes_off_the_gross(self) -> None:
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            code=percent_code(25),
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(500, CAD)
        assert result.amount_due == Money(1500, CAD)
        assert result.code == "SPRING25"

    def test_a_percent_code_floors_rather_than_rounding_up(self) -> None:
        # 333 × 10% = 33.3. Rounding up gives away a cent nobody approved.
        result = quote(
            unit_price=Money(333, CAD),
            ticket_count=1,
            code=percent_code(10),
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(33, CAD)
        assert result.amount_due == Money(300, CAD)

    def test_a_hundred_percent_code_leaves_nothing_to_pay(self) -> None:
        # F-PAY-01: this is a real path — it skips payment and verification entirely.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=2,
            code=percent_code(100),
            max_points_redeem_pct=HALF,
        )
        assert result.amount_due == Money(0, CAD)
        assert result.discount == Money(4000, CAD)

    def test_a_code_is_not_capped_by_max_points_redeem_pct(self) -> None:
        # "Code discounts are not capped — an exec setting a 100% code is doing so
        # deliberately." The 50% cap below must not touch it.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            code=percent_code(90),
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(1800, CAD)

    def test_a_flat_code_uses_the_amount_for_this_currency(self) -> None:
        code = flat_code({CAD: Money(500, CAD), THB: Money(10000, THB)})
        in_cad = quote(
            unit_price=Money(2000, CAD), ticket_count=1, code=code, max_points_redeem_pct=HALF
        )
        in_thb = quote(
            unit_price=Money(45000, THB), ticket_count=1, code=code, max_points_redeem_pct=HALF
        )
        # Two independent amounts. Neither is derived from the other.
        assert in_cad.amount_due == Money(1500, CAD)
        assert in_thb.amount_due == Money(35000, THB)

    def test_a_cad_only_flat_code_is_rejected_on_a_thb_order_not_converted(self) -> None:
        # THE GATE. The code defines no THB amount, so there is no answer — only a refusal.
        code = flat_code({CAD: Money(500, CAD)})
        with pytest.raises(CurrencyUnavailable, match="THB"):
            quote(
                unit_price=Money(45000, THB),
                ticket_count=1,
                code=code,
                max_points_redeem_pct=HALF,
            )

    def test_a_flat_code_larger_than_the_gross_never_becomes_a_refund(self) -> None:
        code = flat_code({CAD: Money(9999, CAD)})
        result = quote(
            unit_price=Money(2000, CAD), ticket_count=1, code=code, max_points_redeem_pct=HALF
        )
        assert result.discount == Money(2000, CAD)
        assert result.amount_due == Money(0, CAD)

    def test_a_code_never_spends_points(self) -> None:
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            code=percent_code(25),
            max_points_redeem_pct=HALF,
        )
        assert result.points_applied == 0


class TestPointsDiscounts:
    def test_points_redeem_at_the_configured_rate(self) -> None:
        # point_value[CAD] = 1 minor unit per point: 400 pts = $4.00.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=400,
            points_balance=1000,
            minor_per_point=1,
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(400, CAD)
        assert result.amount_due == Money(1600, CAD)
        assert result.points_applied == 400

    def test_thb_redeems_at_its_own_independent_rate(self) -> None:
        # point_value[THB] says nothing about point_value[CAD] and is not derived from it.
        result = quote(
            unit_price=Money(45000, THB),
            ticket_count=1,
            points_requested=400,
            points_balance=1000,
            minor_per_point=25,
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(10000, THB)
        assert result.amount_due == Money(35000, THB)

    def test_the_cap_limits_the_discount(self) -> None:
        # 5000 points at 1 minor unit each is $50, but the cap is 50% of a $20 order.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=5000,
            points_balance=5000,
            minor_per_point=1,
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(1000, CAD)
        assert result.amount_due == Money(1000, CAD)
        assert result.points_cap == Money(1000, CAD)

    def test_points_beyond_the_cap_are_not_spent(self) -> None:
        # The planning decision, and the reason it is not a literal reading of F-PAY-01:
        # the member offered 5000 and the cap absorbed 1000, so 1000 is what they spend.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=5000,
            points_balance=5000,
            minor_per_point=1,
            max_points_redeem_pct=HALF,
        )
        assert result.points_applied == 1000

    def test_the_clamp_accounts_for_the_points_rate(self) -> None:
        # At 25 minor units per point the $10.00 cap costs 40 points, not 1000.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=900,
            points_balance=900,
            minor_per_point=25,
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(1000, CAD)
        assert result.points_applied == 40

    def test_an_uncapped_redemption_spends_exactly_what_was_offered(self) -> None:
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=137,
            points_balance=500,
            minor_per_point=1,
            max_points_redeem_pct=HALF,
        )
        assert result.points_applied == 137
        assert result.discount == Money(137, CAD)

    def test_the_cap_floors_rather_than_rounding_up(self) -> None:
        # 50% of 333 is 166.5. Flooring keeps the discount from exceeding the policy.
        result = quote(
            unit_price=Money(333, CAD),
            ticket_count=1,
            points_requested=1000,
            points_balance=1000,
            minor_per_point=1,
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(166, CAD)

    def test_a_per_event_cap_override_is_honoured(self) -> None:
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=5000,
            points_balance=5000,
            minor_per_point=1,
            max_points_redeem_pct=Decimal("0.10"),
        )
        assert result.discount == Money(200, CAD)
        assert result.points_applied == 200

    def test_a_full_cap_of_one_hundred_percent_can_zero_the_order(self) -> None:
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=2000,
            points_balance=2000,
            minor_per_point=1,
            max_points_redeem_pct=Decimal("1.00"),
        )
        assert result.amount_due == Money(0, CAD)
        assert result.points_applied == 2000

    def test_redeeming_more_points_than_the_balance_is_refused(self) -> None:
        with pytest.raises(InsufficientPoints) as caught:
            quote(
                unit_price=Money(2000, CAD),
                ticket_count=1,
                points_requested=500,
                points_balance=100,
                minor_per_point=1,
                max_points_redeem_pct=HALF,
            )
        assert caught.value.requested == 500
        assert caught.value.balance == 100

    def test_an_unconfigured_currency_refuses_rather_than_treating_points_as_worthless(
        self,
    ) -> None:
        # F-EVT-11 should have blocked publish. If it leaked, a null rate must not silently
        # become zero — that spends the member's points and discounts nothing.
        with pytest.raises(PointsNotConfigured, match="THB"):
            quote(
                unit_price=Money(45000, THB),
                ticket_count=1,
                points_requested=400,
                points_balance=1000,
                minor_per_point=None,
                max_points_redeem_pct=HALF,
            )

    def test_no_points_offered_needs_no_rate(self) -> None:
        # The common path: an order with neither a code nor points must not require
        # point_value to be configured at all.
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            points_requested=0,
            minor_per_point=None,
            max_points_redeem_pct=HALF,
        )
        assert result.amount_due == Money(2000, CAD)
        assert result.points_cap is None

    def test_negative_points_are_not_a_credit(self) -> None:
        with pytest.raises(ValueError, match="negative"):
            quote(
                unit_price=Money(2000, CAD),
                ticket_count=1,
                points_requested=-100,
                points_balance=1000,
                minor_per_point=1,
                max_points_redeem_pct=HALF,
            )


class TestExactlyOneDiscount:
    def test_a_code_and_points_together_are_refused(self) -> None:
        # Decision D6 / F-DSC-06. The 400 half of constraint 7; the DB CHECK is the other.
        with pytest.raises(ValueError, match="do not stack"):
            quote(
                unit_price=Money(2000, CAD),
                ticket_count=1,
                code=percent_code(25),
                points_requested=100,
                points_balance=1000,
                minor_per_point=1,
                max_points_redeem_pct=HALF,
            )

    def test_the_refusal_precedes_every_other_check(self) -> None:
        # Both-applied is refused even when the points alone would fail differently, so the
        # member is told the real problem rather than a downstream symptom.
        with pytest.raises(ValueError, match="do not stack"):
            quote(
                unit_price=Money(2000, CAD),
                ticket_count=1,
                code=percent_code(25),
                points_requested=99999,
                points_balance=1,
                minor_per_point=1,
                max_points_redeem_pct=HALF,
            )

    def test_a_code_with_zero_points_is_fine(self) -> None:
        result = quote(
            unit_price=Money(2000, CAD),
            ticket_count=1,
            code=percent_code(25),
            points_requested=0,
            max_points_redeem_pct=HALF,
        )
        assert result.discount == Money(500, CAD)


class TestEveryTermStaysInOneCurrency:
    @pytest.mark.parametrize("currency", [CAD, THB])
    def test_every_amount_returned_is_in_the_orders_currency(self, currency: Currency) -> None:
        result = quote(
            unit_price=Money(2000, currency),
            ticket_count=2,
            points_requested=500,
            points_balance=1000,
            minor_per_point=1,
            max_points_redeem_pct=HALF,
        )
        assert result.gross.currency is currency
        assert result.discount.currency is currency
        assert result.amount_due.currency is currency
        assert result.points_cap is not None and result.points_cap.currency is currency

    def test_amount_due_and_gross_cannot_be_compared_across_currencies(self) -> None:
        # Not a test of pricing so much as proof that a mistake here cannot go quiet: if
        # anyone ever returns a mixed Quote, comparing its parts raises rather than lying.
        cad = quote(unit_price=Money(2000, CAD), ticket_count=1, max_points_redeem_pct=HALF)
        thb = quote(unit_price=Money(2000, THB), ticket_count=1, max_points_redeem_pct=HALF)
        with pytest.raises(CurrencyMismatch):
            _ = cad.amount_due == thb.amount_due


class TestTheFormulaHolds:
    @pytest.mark.parametrize(
        ("unit", "count", "points", "rate", "pct"),
        [
            (2500, 1, 0, 1, "0.50"),
            (2500, 4, 900, 1, "0.50"),
            (333, 3, 77, 5, "0.25"),
            (45000, 2, 1200, 25, "0.75"),
            (0, 2, 0, 1, "0.50"),
            (199, 7, 10000, 3, "1.00"),
        ],
    )
    def test_amount_due_is_gross_minus_discount_and_never_negative(
        self, unit: int, count: int, points: int, rate: int, pct: str
    ) -> None:
        # The invariant the DB CHECK order_amount_due_is_derived enforces on the row.
        result = quote(
            unit_price=Money(unit, CAD),
            ticket_count=count,
            points_requested=points,
            points_balance=100000,
            minor_per_point=rate,
            max_points_redeem_pct=Decimal(pct),
        )
        assert result.amount_due == result.gross - result.discount
        assert result.amount_due.minor >= 0
        assert result.discount.minor >= 0
        assert result.discount <= result.gross

    @pytest.mark.parametrize(
        ("points", "rate", "pct"),
        [(900, 1, "0.50"), (77, 5, "0.25"), (1200, 25, "0.75"), (10000, 3, "1.00")],
    )
    def test_the_points_charged_are_worth_the_discount_given(
        self, points: int, rate: int, pct: str
    ) -> None:
        # The clamp must never charge for more value than it delivered, nor deliver value
        # the member did not pay for.
        result = quote(
            unit_price=Money(4000, CAD),
            ticket_count=1,
            points_requested=points,
            points_balance=100000,
            minor_per_point=rate,
            max_points_redeem_pct=Decimal(pct),
        )
        assert result.points_applied <= points
        assert result.points_applied * rate >= result.discount.minor
        assert (result.points_applied - 1) * rate < result.discount.minor
