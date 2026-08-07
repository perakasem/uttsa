"""Domain errors."""


class CurrencyMismatch(Exception):
    """Raised on any operation mixing two currencies. There is no conversion path."""


class CurrencyUnavailable(Exception):
    """A price or discount is not defined in the currency being asked for (F-DSC-05).

    Deliberately not a `CurrencyMismatch`: nothing was mixed. The caller asked for an
    amount in THB and the code only defines CAD, so there is no answer — and the *only*
    correct response is to say so. Converting the CAD amount would be the bug this whole
    schema exists to prevent.
    """


class EventNotBookable(Exception):
    """Seats cannot be held on this event in its current status (F-EVT-01, F-EVT-06).

    A draft has not been reviewed; a cancelled event has no seats to sell. The status is
    carried so the route can tell 404 (the caller must not learn a draft exists) from 409
    (they already knew, and it just closed).
    """

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


class CapacityExceeded(Exception):
    """Not enough seats left to satisfy a hold (F-EVT-04)."""

    def __init__(self, requested: int, remaining: int) -> None:
        super().__init__(f"{requested} seats requested, {remaining} remaining")
        self.requested = requested
        self.remaining = remaining


class HolderConflict(Exception):
    """A person already holds a ticket to this event (F-GST-05, indexes 9a/9b)."""

    def __init__(self, holder: str) -> None:
        super().__init__(f"{holder} already holds a ticket to this event")
        self.holder = holder


class InsufficientPoints(Exception):
    """A member tried to redeem more points than they hold (F-PTS-03)."""

    def __init__(self, requested: int, balance: int) -> None:
        super().__init__(f"{requested} points requested, balance is {balance}")
        self.requested = requested
        self.balance = balance


class PointsNotConfigured(Exception):
    """No `point_value` row for this currency, so a point has no value here (F-EVT-11).

    Reaching this means the publish gate leaked: `F-EVT-11` blocks enabling a currency on
    an event before `point_value[<currency>]` exists. It is raised rather than treated as a
    zero rate because "a point is worth nothing in THB" and "nobody has set the THB rate
    yet" are different facts, and only one of them should silently cost a member points.
    """
