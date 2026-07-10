"""Money value object (F-MNY-01..05).

Integer minor units plus a currency. Every binary operation across two different
currencies raises CurrencyMismatch — including equality. There is no conversion.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from pydantic import BaseModel, field_validator

from api.domain.errors import CurrencyMismatch


class Currency(str, Enum):
    CAD = "CAD"
    THB = "THB"


@dataclass(frozen=True, slots=True)
class Money:
    minor: int
    currency: Currency

    def __post_init__(self) -> None:
        # bool is an int subclass — reject it explicitly along with float/Decimal/etc.
        if not isinstance(self.minor, int) or isinstance(self.minor, bool):
            raise TypeError(f"Money.minor must be int, got {type(self.minor).__name__}")
        if not isinstance(self.currency, Currency):
            raise TypeError(f"Money.currency must be Currency, got {type(self.currency).__name__}")

    def _require_same_currency(self, other: Money, op: str) -> None:
        if self.currency is not other.currency:
            raise CurrencyMismatch(f"cannot {op} {self.currency.value} and {other.currency.value}")

    def __add__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._require_same_currency(other, "add")
        return Money(self.minor + other.minor, self.currency)

    def __sub__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._require_same_currency(other, "subtract")
        return Money(self.minor - other.minor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.minor, self.currency)

    def __mul__(self, other: int) -> Money:
        # Scalar int multiply only (ticket_count × unit_price). No float, no Money×Money.
        if isinstance(other, Money):
            raise TypeError("cannot multiply Money by Money")
        if not isinstance(other, int) or isinstance(other, bool):
            raise TypeError(f"Money can only be multiplied by int, got {type(other).__name__}")
        return Money(self.minor * other, self.currency)

    __rmul__ = __mul__

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        # PRD §6.1: every comparison raises on mismatch — never silently False.
        self._require_same_currency(other, "compare")
        return self.minor == other.minor

    def __hash__(self) -> int:
        return hash((self.minor, self.currency))

    def __lt__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._require_same_currency(other, "compare")
        return self.minor < other.minor

    def __le__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._require_same_currency(other, "compare")
        return self.minor <= other.minor

    def __gt__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._require_same_currency(other, "compare")
        return self.minor > other.minor

    def __ge__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._require_same_currency(other, "compare")
        return self.minor >= other.minor


def sum_by_currency(items: Iterable[Money]) -> dict[Currency, Money]:
    """Aggregate per currency (F-MNY-05). Never mixes buckets."""
    totals: dict[Currency, Money] = {}
    for item in items:
        if item.currency in totals:
            totals[item.currency] = totals[item.currency] + item
        else:
            totals[item.currency] = item
    return totals


def sum_mixed(items: Iterable[Money]) -> Money:
    """Sum a single-currency iterable; raise CurrencyMismatch if more than one appears.

    The helper that refuses: it never picks a winner.
    """
    total: Money | None = None
    for item in items:
        total = item if total is None else total + item
    if total is None:
        raise ValueError("sum_mixed requires at least one Money")
    return total


class MoneySchema(BaseModel):
    """Wire format (F-MNY-04): {"minor": int, "currency": "CAD"}."""

    minor: int
    currency: Currency

    @field_validator("minor", mode="before")
    @classmethod
    def _reject_non_int(cls, v: Any) -> Any:
        if not isinstance(v, int) or isinstance(v, bool):
            raise ValueError("minor must be an integer")
        return v

    @classmethod
    def from_money(cls, money: Money) -> MoneySchema:
        return cls(minor=money.minor, currency=money.currency)

    def to_money(self) -> Money:
        return Money(self.minor, Currency(self.currency))
