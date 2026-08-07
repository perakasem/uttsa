"""Discount codes, pure layer (F-DSC-01..06).

Part of the cross-currency guard suite: the `flat` code cases below are the ones that would
be silently wrong if anybody ever added a conversion path.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from api.db.models import DiscountType
from api.domain.discounts import (
    CodeSpec,
    applied_to,
    assert_single_discount,
    normalize,
    validation_errors,
)
from api.domain.errors import CurrencyUnavailable
from api.domain.money import Currency, Money

pytestmark = pytest.mark.currency

NOW = datetime.datetime(2026, 8, 6, 12, 0, tzinfo=datetime.UTC)
EVENT_ID = uuid.uuid4()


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


class TestFlatCodesAreCurrencyBound:
    def test_cad_only_code_on_a_thb_order_raises(self) -> None:
        # The chunk 3 gate. A flat CAD code applied to a THB order is REJECTED, never
        # converted. If this ever returns a value, something learned a cross-currency rate.
        code = flat_code({Currency.CAD: Money(500, Currency.CAD)})
        with pytest.raises(CurrencyUnavailable):
            applied_to(Money(2500, Currency.THB), code)

    def test_the_error_names_what_the_code_does_define(self) -> None:
        code = flat_code({Currency.CAD: Money(500, Currency.CAD)})
        with pytest.raises(CurrencyUnavailable, match="defines CAD"):
            applied_to(Money(2500, Currency.THB), code)

    def test_a_code_defining_both_currencies_uses_only_the_matching_one(self) -> None:
        code = flat_code(
            {Currency.CAD: Money(500, Currency.CAD), Currency.THB: Money(12000, Currency.THB)}
        )
        assert applied_to(Money(2500, Currency.CAD), code) == Money(500, Currency.CAD)
        assert applied_to(Money(50000, Currency.THB), code) == Money(12000, Currency.THB)

    def test_the_two_amounts_are_unrelated(self) -> None:
        # 500 CAD-cents and 12000 satang are hand-entered and independent (PRD §6.2). The
        # THB result must not be derivable from the CAD one by any factor.
        code = flat_code(
            {Currency.CAD: Money(500, Currency.CAD), Currency.THB: Money(12000, Currency.THB)}
        )
        thb = applied_to(Money(50000, Currency.THB), code)
        assert thb.currency is Currency.THB
        assert thb.minor == 12000

    def test_defines_reports_currency_coverage(self) -> None:
        code = flat_code({Currency.CAD: Money(500, Currency.CAD)})
        assert code.defines(Currency.CAD)
        assert not code.defines(Currency.THB)


class TestPercentCodesAreCurrencyAgnostic:
    def test_percent_applies_in_either_currency(self) -> None:
        code = percent_code(25)
        assert applied_to(Money(2000, Currency.CAD), code) == Money(500, Currency.CAD)
        assert applied_to(Money(40000, Currency.THB), code) == Money(10000, Currency.THB)

    def test_percent_code_defines_every_currency(self) -> None:
        code = percent_code()
        assert code.defines(Currency.CAD)
        assert code.defines(Currency.THB)

    def test_the_discount_keeps_the_gross_currency(self) -> None:
        result = applied_to(Money(40000, Currency.THB), percent_code(10))
        assert result.currency is Currency.THB

    def test_fractional_minor_units_floor(self) -> None:
        # 33% of 1001 cents is 330.33. Floor: the discount is what is given away, and
        # rounding it up gives away a cent nobody approved.
        assert applied_to(Money(1001, Currency.CAD), percent_code(33)) == Money(330, Currency.CAD)


class TestTheDiscountNeverExceedsTheBill:
    def test_hundred_percent_discounts_exactly_the_gross(self) -> None:
        gross = Money(2500, Currency.CAD)
        assert applied_to(gross, percent_code(100)) == gross

    def test_a_flat_code_larger_than_the_order_is_clamped(self) -> None:
        # Otherwise amount_due goes negative and a discount silently becomes a refund.
        code = flat_code({Currency.CAD: Money(5000, Currency.CAD)})
        assert applied_to(Money(2500, Currency.CAD), code) == Money(2500, Currency.CAD)


class TestNoStacking:
    def test_a_code_and_points_together_raise(self) -> None:
        # F-DSC-06 / D6. The API half of constraint 7; the DB CHECK is the other half.
        with pytest.raises(ValueError, match="do not stack"):
            assert_single_discount(uuid.uuid4(), 100)

    def test_a_code_alone_is_fine(self) -> None:
        assert_single_discount(uuid.uuid4(), 0)

    def test_points_alone_are_fine(self) -> None:
        assert_single_discount(None, 100)


class TestNormalization:
    @pytest.mark.parametrize("raw", ["spring25", " SPRING25 ", "Spring25", "sPrInG25"])
    def test_every_spelling_normalizes_to_one_code(self, raw: str) -> None:
        assert normalize(raw) == "SPRING25"


class TestValidationErrors:
    def _errors(self, code: CodeSpec, *, member_uses: int = 0) -> list[str]:
        return validation_errors(code, now=NOW, event_id=EVENT_ID, member_uses=member_uses)

    def test_a_usable_code_has_no_errors(self) -> None:
        assert self._errors(percent_code()) == []

    def test_deactivated(self) -> None:
        assert "no longer active" in " ".join(self._errors(percent_code(active=False)))

    def test_not_yet_valid(self) -> None:
        code = percent_code(valid_from=NOW + datetime.timedelta(days=1))
        assert "not valid until" in " ".join(self._errors(code))

    def test_expired(self) -> None:
        code = percent_code(valid_to=NOW - datetime.timedelta(days=1))
        assert "expired on" in " ".join(self._errors(code))

    def test_usage_limit_reached(self) -> None:
        code = percent_code(usage_limit=10, used_count=10)
        assert "usage limit" in " ".join(self._errors(code))

    def test_per_member_limit_reached(self) -> None:
        assert "already used" in " ".join(self._errors(percent_code(), member_uses=1))

    def test_wrong_event(self) -> None:
        code = percent_code(applicable_event_ids=frozenset({uuid.uuid4()}))
        assert "does not apply to this event" in " ".join(self._errors(code))

    def test_an_empty_event_list_means_every_event(self) -> None:
        assert self._errors(percent_code(applicable_event_ids=frozenset())) == []

    def test_every_broken_rule_is_reported_not_just_the_first(self) -> None:
        # A member told one reason at a time emails an exec once per round trip.
        code = percent_code(active=False, usage_limit=1, used_count=1)
        assert len(self._errors(code, member_uses=5)) == 3

    def test_validity_does_not_depend_on_currency(self) -> None:
        # Currency is applied_to's job: the answer depends on the order, not the code.
        code = flat_code({Currency.CAD: Money(500, Currency.CAD)})
        assert self._errors(code) == []
