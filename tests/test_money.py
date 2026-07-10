"""Cross-currency guard suite for the Money value object (F-MNY-01..05)."""

import pytest

from api.domain.errors import CurrencyMismatch
from api.domain.money import Currency, Money, MoneySchema, sum_by_currency, sum_mixed

CAD_100 = Money(100, Currency.CAD)
THB_100 = Money(100, Currency.THB)

pytestmark = pytest.mark.currency


class TestCrossCurrencyRaises:
    def test_add_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 + THB_100

    def test_sub_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 - THB_100

    def test_lt_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 < THB_100

    def test_le_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 <= THB_100

    def test_gt_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 > THB_100

    def test_ge_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 >= THB_100

    def test_eq_raises_never_false(self) -> None:
        # PRD §6.1: equality across currencies raises, never returns False.
        with pytest.raises(CurrencyMismatch):
            CAD_100 == THB_100

    def test_ne_raises(self) -> None:
        with pytest.raises(CurrencyMismatch):
            CAD_100 != THB_100


class TestConstruction:
    def test_float_minor_raises(self) -> None:
        with pytest.raises(TypeError):
            Money(100.0, Currency.CAD)  # type: ignore[arg-type]

    def test_bool_minor_raises(self) -> None:
        with pytest.raises(TypeError):
            Money(True, Currency.CAD)  # type: ignore[arg-type]

    def test_string_currency_raises(self) -> None:
        with pytest.raises(TypeError):
            Money(100, "CAD")  # type: ignore[arg-type]

    def test_frozen(self) -> None:
        with pytest.raises(AttributeError):
            CAD_100.minor = 200  # type: ignore[misc]


class TestSameCurrencyOps:
    def test_add(self) -> None:
        assert CAD_100 + Money(50, Currency.CAD) == Money(150, Currency.CAD)

    def test_sub(self) -> None:
        assert CAD_100 - Money(30, Currency.CAD) == Money(70, Currency.CAD)

    def test_neg(self) -> None:
        assert -CAD_100 == Money(-100, Currency.CAD)

    def test_comparisons(self) -> None:
        assert Money(50, Currency.CAD) < CAD_100
        assert Money(100, Currency.CAD) <= CAD_100
        assert CAD_100 > Money(50, Currency.CAD)
        assert CAD_100 >= Money(100, Currency.CAD)

    def test_scalar_int_multiply(self) -> None:
        assert CAD_100 * 3 == Money(300, Currency.CAD)
        assert 3 * CAD_100 == Money(300, Currency.CAD)

    def test_float_multiply_raises(self) -> None:
        with pytest.raises(TypeError):
            CAD_100 * 1.5  # type: ignore[operator]

    def test_money_multiply_raises(self) -> None:
        with pytest.raises(TypeError):
            CAD_100 * Money(2, Currency.CAD)  # type: ignore[operator]

    def test_hashable(self) -> None:
        assert len({CAD_100, Money(100, Currency.CAD), THB_100}) == 2


class TestAggregates:
    def test_sum_by_currency(self) -> None:
        result = sum_by_currency(
            [CAD_100, Money(50, Currency.CAD), THB_100, Money(25, Currency.THB)]
        )
        assert result == {
            Currency.CAD: Money(150, Currency.CAD),
            Currency.THB: Money(125, Currency.THB),
        }

    def test_sum_by_currency_empty(self) -> None:
        assert sum_by_currency([]) == {}

    def test_sum_mixed_raises_on_two_currencies(self) -> None:
        with pytest.raises(CurrencyMismatch):
            sum_mixed([CAD_100, THB_100])

    def test_sum_mixed_single_currency(self) -> None:
        assert sum_mixed([CAD_100, Money(50, Currency.CAD)]) == Money(150, Currency.CAD)

    def test_sum_mixed_empty_raises(self) -> None:
        with pytest.raises(ValueError):
            sum_mixed([])


class TestSerialization:
    def test_round_trip(self) -> None:
        schema = MoneySchema.from_money(CAD_100)
        assert schema.model_dump() == {"minor": 100, "currency": Currency.CAD}
        assert schema.model_dump(mode="json") == {"minor": 100, "currency": "CAD"}
        assert schema.to_money() == CAD_100

    def test_deserialize_from_wire(self) -> None:
        schema = MoneySchema.model_validate({"minor": 250, "currency": "THB"})
        assert schema.to_money() == Money(250, Currency.THB)

    def test_deserialize_float_minor_raises(self) -> None:
        with pytest.raises(ValueError):
            MoneySchema.model_validate({"minor": 100.5, "currency": "CAD"})
